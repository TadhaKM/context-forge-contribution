# -*- coding: utf-8 -*-
"""Analytics event-ingestion load test — target 10,000 events/second.

Validates that the UsageAnalyticsService event pipeline (HTTP ingest →
in-memory buffer → DB batch flush + Redis real-time counters) can sustain
≥10 000 events/second with <1 % error rate.

Usage (headless, 10 k users spawned at 500/s for 60 s):
    locust -f tests/loadtest/locustfile_analytics_10k.py \\
        --host=http://localhost:8000 \\
        --users=500 --spawn-rate=50 --run-time=60s --headless \\
        --csv=tests/loadtest/results/analytics_10k

Environment variables (can also be set via .env):
    MCPGATEWAY_BEARER_TOKEN  JWT token with analytics write permission

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

# Standard
import json
import logging
import os
import random
import string
import time
import uuid
from pathlib import Path
from typing import Any

# Third-Party
from locust import between, events, task
from locust.contrib.fasthttp import FastHttpUser

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _load_env_file() -> dict[str, str]:
    env_vars: dict[str, str] = {}
    search_paths = [
        Path.cwd() / ".env",
        Path.cwd().parent / ".env",
        Path.cwd().parent.parent / ".env",
        Path(__file__).parent.parent.parent / ".env",
    ]
    for path in search_paths:
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if "=" in line:
                        key, _, value = line.partition("=")
                        env_vars[key.strip()] = value.strip().strip("\"'")
            break
    return env_vars


_ENV = _load_env_file()

_TOOL_IDS = [f"tool_{i}" for i in range(1, 51)]  # 50 distinct tools
_ERROR_TYPES = ["timeout", "network", "validation", "authentication", "rate_limit", "server_error", None]
_INTERACTION_TYPES = ["invoke", "view", "dismiss"]


def _random_payload() -> dict[str, Any]:
    """Generate a randomised analytics event payload."""
    success = random.random() > 0.05  # 95 % success rate
    error_type = None
    error_message = None
    if not success:
        error_type = random.choice(_ERROR_TYPES[:-1])  # exclude None
        error_message = f"Simulated {error_type} error"

    return {
        "tool_id": random.choice(_TOOL_IDS),
        "execution_duration_ms": random.randint(10, 2000),
        "success": success,
        "error_message": error_message,
        "error_type": error_type,
        "session_id": uuid.uuid4().hex,
        "interaction_type": random.choice(_INTERACTION_TYPES),
        "context_hash": uuid.uuid4().hex[:16],
        "input_size_bytes": random.randint(64, 65536),
        "output_size_bytes": random.randint(64, 131072),
    }


# ---------------------------------------------------------------------------
# Locust user
# ---------------------------------------------------------------------------


class AnalyticsIngestUser(FastHttpUser):
    """Simulates a client continuously posting tool-usage events.

    Each virtual user fires one request per iteration (no wait time) to
    maximise throughput.  At 500 users × ~20 req/s each = 10 000 req/s.
    """

    # Keep wait very short so we approach 10k RPS with 500 users
    wait_time = between(0.0, 0.05)

    def on_start(self) -> None:
        token = os.environ.get("MCPGATEWAY_BEARER_TOKEN") or _ENV.get("MCPGATEWAY_BEARER_TOKEN", "")
        if not token:
            # Try to read from BASIC_AUTH_USER / BASIC_AUTH_PASSWORD as fallback hint
            logger.warning(
                "MCPGATEWAY_BEARER_TOKEN not set — requests will likely return 401. "
                "Generate a token with: python -m mcpgateway.utils.create_jwt_token"
            )
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

    @task
    def post_analytics_event(self) -> None:
        """POST one tool-usage event to the analytics endpoint."""
        payload = _random_payload()
        with self.client.post(
            "/api/v1/analytics/tool-usage",
            data=json.dumps(payload),
            headers=self.headers,
            catch_response=True,
            name="POST /api/v1/analytics/tool-usage",
        ) as resp:
            if resp.status_code == 201:
                resp.success()
            elif resp.status_code in (401, 403):
                resp.failure(f"Auth error {resp.status_code}: check MCPGATEWAY_BEARER_TOKEN")
            else:
                resp.failure(f"Unexpected status {resp.status_code}: {resp.text[:200]}")


# ---------------------------------------------------------------------------
# Locust hooks — summary metrics at the end of the test
# ---------------------------------------------------------------------------


@events.quitting.add_listener
def on_quitting(environment: Any, **kwargs: Any) -> None:
    """Print a final throughput summary when the test ends."""
    stats = environment.stats.total
    duration = stats.use_response_times_cache and 1 or max(stats.num_requests / max(stats.current_rps, 1), 1)
    error_rate = (stats.num_failures / max(stats.num_requests, 1)) * 100

    logger.info("=" * 60)
    logger.info("Analytics 10k Events/Sec Load Test — Final Report")
    logger.info("=" * 60)
    logger.info(f"Total requests  : {stats.num_requests:,}")
    logger.info(f"Failures        : {stats.num_failures:,}  ({error_rate:.2f}%)")
    logger.info(f"Peak RPS        : {stats.current_rps:.1f}")
    logger.info(f"Avg resp time   : {stats.avg_response_time:.1f} ms")
    logger.info(f"95th percentile : {stats.get_response_time_percentile(0.95):.1f} ms")
    logger.info(f"99th percentile : {stats.get_response_time_percentile(0.99):.1f} ms")
    logger.info("=" * 60)

    target_rps = 10_000
    target_error_pct = 1.0
    passed = stats.current_rps >= target_rps and error_rate <= target_error_pct
    if passed:
        logger.info("RESULT: PASS — ≥10,000 events/s with <1% error rate achieved")
    else:
        reasons = []
        if stats.current_rps < target_rps:
            reasons.append(f"RPS {stats.current_rps:.1f} < {target_rps}")
        if error_rate > target_error_pct:
            reasons.append(f"error rate {error_rate:.2f}% > {target_error_pct}%")
        logger.warning(f"RESULT: FAIL — {'; '.join(reasons)}")

    environment.process_exit_code = 0 if passed else 1
