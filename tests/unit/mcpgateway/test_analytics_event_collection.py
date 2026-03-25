# -*- coding: utf-8 -*-
"""Unit tests for the analytics event-collection enhancements (issue #79).

Tests cover:
- ErrorType enum and classify() helper
- New fields (input_size_bytes, output_size_bytes, error_type) stored on events
- Periodic buffer flush background task
- RealTimeMetricsService Redis counters

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

# Standard
import asyncio
import os
import tempfile
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

# Third-Party
import pytest

# First-Party
import mcpgateway.db as db_mod
from mcpgateway.config import settings
from mcpgateway.db import ToolUsageEvent, fresh_db_session
from mcpgateway.services.usage_analytics_service import (
    ErrorType,
    RealTimeMetricsService,
    UsageAnalyticsService,
    usage_analytics_service,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _isolated_db(monkeypatch, tmp_path):
    """Each test gets its own in-memory SQLite database."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    db_path = tmp_path / "test_analytics.db"
    url = f"sqlite:///{db_path}"
    engine = create_engine(url, connect_args={"check_same_thread": False}, poolclass=StaticPool)
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    monkeypatch.setattr(db_mod, "engine", engine, raising=False)
    monkeypatch.setattr(db_mod, "SessionLocal", TestSession, raising=False)
    db_mod.Base.metadata.create_all(bind=engine)

    yield

    engine.dispose()


@pytest.fixture
async def svc(monkeypatch) -> UsageAnalyticsService:
    """Return an initialized UsageAnalyticsService with Redis disabled."""
    monkeypatch.setattr(settings, "analytics_enabled", True, raising=False)
    monkeypatch.setattr(settings, "analytics_cleanup_enabled", False, raising=False)

    service = UsageAnalyticsService()

    async def _no_redis():
        return None

    # get_redis_client is async, so patch with a coroutine function returning None
    with patch("mcpgateway.services.usage_analytics_service.get_redis_client", new=_no_redis):
        await service.initialize()

    yield service

    await service.shutdown()


# ---------------------------------------------------------------------------
# ErrorType tests
# ---------------------------------------------------------------------------


class TestErrorTypeEnum:
    def test_values_are_strings(self):
        assert ErrorType.timeout == "timeout"
        assert ErrorType.network == "network"
        assert ErrorType.validation == "validation"
        assert ErrorType.authentication == "authentication"
        assert ErrorType.rate_limit == "rate_limit"
        assert ErrorType.server_error == "server_error"
        assert ErrorType.unknown == "unknown"

    def test_classify_timeout(self):
        assert ErrorType.classify(TimeoutError("connection timed out")) == ErrorType.timeout

    def test_classify_connection_error(self):
        class ConnErr(ConnectionError):
            pass

        assert ErrorType.classify(ConnErr("socket closed")) == ErrorType.network

    def test_classify_value_error(self):
        assert ErrorType.classify(ValueError("invalid input")) == ErrorType.validation

    def test_classify_permission_error(self):
        assert ErrorType.classify(PermissionError("unauthorized")) == ErrorType.authentication

    def test_classify_generic_exception(self):
        assert ErrorType.classify(Exception("something went wrong")) == ErrorType.unknown

    def test_classify_rate_limit_by_message(self):
        exc = RuntimeError("rate limit exceeded: 429")
        assert ErrorType.classify(exc) == ErrorType.rate_limit

    def test_classify_server_error_by_message(self):
        exc = RuntimeError("upstream returned 500 internal server error")
        assert ErrorType.classify(exc) == ErrorType.server_error


# ---------------------------------------------------------------------------
# Payload size and error_type field tests
# ---------------------------------------------------------------------------


class TestNewEventFields:
    @pytest.mark.asyncio
    async def test_input_output_bytes_stored(self, svc):
        """input_size_bytes and output_size_bytes are persisted correctly."""
        await svc.record_usage_event(
            user_email="u@example.com",
            tool_id="tool_x",
            success=True,
            input_size_bytes=1024,
            output_size_bytes=2048,
        )
        await svc._flush_event_buffer()

        with fresh_db_session() as session:
            from sqlalchemy import select

            events = session.execute(select(ToolUsageEvent).where(ToolUsageEvent.tool_id == "tool_x")).scalars().all()
            assert len(events) == 1
            assert events[0].input_size_bytes == 1024
            assert events[0].output_size_bytes == 2048

    @pytest.mark.asyncio
    async def test_error_type_stored_as_string(self, svc):
        """error_type enum is serialised to string in the database."""
        await svc.record_usage_event(
            user_email="u@example.com",
            tool_id="tool_y",
            success=False,
            error_message="timed out",
            error_type=ErrorType.timeout,
        )
        await svc._flush_event_buffer()

        with fresh_db_session() as session:
            from sqlalchemy import select

            events = session.execute(select(ToolUsageEvent).where(ToolUsageEvent.tool_id == "tool_y")).scalars().all()
            assert len(events) == 1
            assert events[0].error_type == "timeout"

    @pytest.mark.asyncio
    async def test_error_type_accepts_raw_string(self, svc):
        """error_type can be passed as a plain string."""
        await svc.record_usage_event(
            user_email="u@example.com",
            tool_id="tool_z",
            success=False,
            error_type="network",
        )
        await svc._flush_event_buffer()

        with fresh_db_session() as session:
            from sqlalchemy import select

            events = session.execute(select(ToolUsageEvent).where(ToolUsageEvent.tool_id == "tool_z")).scalars().all()
            assert events[0].error_type == "network"

    @pytest.mark.asyncio
    async def test_null_fields_remain_null(self, svc):
        """Omitted new fields default to None."""
        await svc.record_usage_event(user_email="u@example.com", tool_id="tool_null", success=True)
        await svc._flush_event_buffer()

        with fresh_db_session() as session:
            from sqlalchemy import select

            events = session.execute(select(ToolUsageEvent).where(ToolUsageEvent.tool_id == "tool_null")).scalars().all()
            assert events[0].input_size_bytes is None
            assert events[0].output_size_bytes is None
            assert events[0].error_type is None


# ---------------------------------------------------------------------------
# Periodic flush task tests
# ---------------------------------------------------------------------------


class TestPeriodicFlushTask:
    @pytest.mark.asyncio
    async def test_flush_task_created_on_init(self, svc):
        """A background flush task is started when the service initializes."""
        assert svc._flush_task is not None
        assert not svc._flush_task.done()

    @pytest.mark.asyncio
    async def test_flush_task_cancelled_on_shutdown(self, monkeypatch, svc):
        """The flush task is cancelled and events are flushed on shutdown."""
        monkeypatch.setattr(settings, "analytics_enabled", True, raising=False)
        # Buffer one event then shut down
        await svc.record_usage_event(user_email="u@example.com", tool_id="shutdown_tool", success=True)
        assert len(svc._event_buffer) == 1

        await svc.shutdown()

        assert svc._flush_task.done()
        # Buffer should have been flushed on shutdown
        assert len(svc._event_buffer) == 0

    @pytest.mark.asyncio
    async def test_periodic_loop_flushes_events(self, monkeypatch):
        """The periodic loop drains the buffer when it fires."""
        monkeypatch.setattr(settings, "analytics_enabled", True, raising=False)
        monkeypatch.setattr(settings, "analytics_cleanup_enabled", False, raising=False)

        service = UsageAnalyticsService()
        service._buffer_timeout = 0.05  # 50 ms for speed in tests

        flushed_batches: list[list] = []

        async def fake_do_flush(events):
            flushed_batches.append(events)

        service._do_flush = fake_do_flush

        with patch("mcpgateway.services.usage_analytics_service.get_redis_client", return_value=None):
            await service.initialize()

        # Add events to buffer manually (bypass opt-out check)
        async with service._buffer_lock:
            service._event_buffer.extend([{"id": "1", "tool_id": "t"}])

        # Wait long enough for the periodic loop to fire
        await asyncio.sleep(0.2)

        await service.shutdown()

        assert any(len(b) > 0 for b in flushed_batches), "Expected at least one periodic flush"


# ---------------------------------------------------------------------------
# RealTimeMetricsService tests
# ---------------------------------------------------------------------------


class TestRealTimeMetricsService:
    """Tests for Redis sliding-window counters."""

    def _make_redis(self) -> AsyncMock:
        """Build a minimal mock Redis client."""
        redis = AsyncMock()
        redis.pipeline = MagicMock(return_value=AsyncMock())
        pipe = redis.pipeline.return_value
        pipe.__aenter__ = AsyncMock(return_value=pipe)
        pipe.__aexit__ = AsyncMock(return_value=False)
        pipe.zadd = AsyncMock()
        pipe.zremrangebyscore = AsyncMock()
        pipe.expire = AsyncMock()
        pipe.pfadd = AsyncMock()
        pipe.execute = AsyncMock(return_value=[1, 0, True, 1, True])
        redis.zcount = AsyncMock(return_value=42)
        redis.pfcount = AsyncMock(return_value=7)
        return redis

    @pytest.mark.asyncio
    async def test_record_invocation_calls_pipeline(self):
        redis = self._make_redis()
        svc = RealTimeMetricsService(redis)
        await svc.record_invocation("tool123", "user@example.com")

        pipe = redis.pipeline.return_value
        pipe.zadd.assert_called_once()
        pipe.pfadd.assert_called_once()
        pipe.execute.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_invocation_count_returns_zcount(self):
        redis = self._make_redis()
        svc = RealTimeMetricsService(redis)
        count = await svc.get_invocation_count("tool123")
        assert count == 42
        redis.zcount.assert_called_once()
        # Verify key format
        call_args = redis.zcount.call_args
        assert call_args[0][0] == "tool:tool123:invocations"

    @pytest.mark.asyncio
    async def test_get_unique_user_count_returns_pfcount(self):
        redis = self._make_redis()
        svc = RealTimeMetricsService(redis)
        count = await svc.get_unique_user_count("tool456")
        assert count == 7
        redis.pfcount.assert_called_once_with("tool:tool456:users")

    @pytest.mark.asyncio
    async def test_record_invocation_uses_correct_keys(self):
        redis = self._make_redis()
        svc = RealTimeMetricsService(redis)
        await svc.record_invocation("my_tool", "alice@example.com")

        pipe = redis.pipeline.return_value
        # zadd should be called with the invocations key
        zadd_key = pipe.zadd.call_args[0][0]
        assert zadd_key == "tool:my_tool:invocations"
        # pfadd should be called with the users key and the email
        pfadd_args = pipe.pfadd.call_args[0]
        assert pfadd_args[0] == "tool:my_tool:users"
        assert "alice@example.com" in pfadd_args

    @pytest.mark.asyncio
    async def test_redis_counter_integrated_into_record_event(self, monkeypatch):
        """When Redis is available, record_usage_event updates real-time counters."""
        monkeypatch.setattr(settings, "analytics_enabled", True, raising=False)
        monkeypatch.setattr(settings, "analytics_cleanup_enabled", False, raising=False)

        redis = self._make_redis()
        service = UsageAnalyticsService()

        async def fake_get_redis():
            return redis

        redis.ping = AsyncMock(return_value=True)

        with patch("mcpgateway.services.usage_analytics_service.get_redis_client", new=fake_get_redis):
            await service.initialize()

        assert service._rt_metrics is not None

        await service.record_usage_event(user_email="u@example.com", tool_id="rt_tool", success=True)

        # Pipeline should have been executed once for the real-time counter update
        pipe = redis.pipeline.return_value
        pipe.execute.assert_called()

        await service.shutdown()


# ---------------------------------------------------------------------------
# Integration: new fields round-trip through the full service
# ---------------------------------------------------------------------------


class TestFullRoundTrip:
    @pytest.mark.asyncio
    async def test_all_new_fields_round_trip(self, svc):
        """Full round-trip: record → flush → verify DB row."""
        await svc.record_usage_event(
            user_email="rt@example.com",
            tool_id="roundtrip_tool",
            execution_duration_ms=250,
            success=False,
            error_message="upstream 500",
            error_type=ErrorType.server_error,
            session_id="sess-abc",
            user_role="developer",
            interaction_type="invoke",
            input_size_bytes=512,
            output_size_bytes=4096,
        )
        await svc._flush_event_buffer()

        with fresh_db_session() as session:
            from sqlalchemy import select

            row = session.execute(select(ToolUsageEvent).where(ToolUsageEvent.tool_id == "roundtrip_tool")).scalars().first()
            assert row is not None
            assert row.user_email == "rt@example.com"
            assert row.execution_duration_ms == 250
            assert row.success is False
            assert row.error_message == "upstream 500"
            assert row.error_type == "server_error"
            assert row.session_id == "sess-abc"
            assert row.user_role == "developer"
            assert row.input_size_bytes == 512
            assert row.output_size_bytes == 4096
