# -*- coding: utf-8 -*-
"""Unit tests for the AnomalyDetectionService.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from mcpgateway.services.anomaly_detection_service import AnomalyDetectionService


def _make_hourly_row(total=100, success=95, failure=5, p95=0.5):
    """Create a mock hourly metrics row."""
    return SimpleNamespace(
        total_count=total,
        success_count=success,
        failure_count=failure,
        p95_response_time=p95,
    )


@pytest.fixture
def service():
    return AnomalyDetectionService()


class TestUsageDropDetection:
    def test_no_drop_when_recent_equals_baseline(self, service):
        """Same values everywhere => std_dev=0, threshold=avg, recent=avg => no drop."""
        baseline = [_make_hourly_row(total=100) for _ in range(7)]
        recent = [_make_hourly_row(total=100) for _ in range(3)]
        result = service._detect_usage_drop(baseline, recent)
        assert result is None

    def test_no_drop_with_natural_variance(self, service):
        """With variance, a small dip stays within threshold."""
        baseline = [
            _make_hourly_row(total=80),
            _make_hourly_row(total=120),
            _make_hourly_row(total=90),
            _make_hourly_row(total=110),
            _make_hourly_row(total=100),
            _make_hourly_row(total=95),
            _make_hourly_row(total=105),
        ]
        recent = [_make_hourly_row(total=85) for _ in range(3)]
        result = service._detect_usage_drop(baseline, recent)
        assert result is None

    def test_detects_severe_drop(self, service):
        baseline = [_make_hourly_row(total=100) for _ in range(7)]
        recent = [_make_hourly_row(total=10) for _ in range(3)]
        result = service._detect_usage_drop(baseline, recent)
        assert result is not None
        assert result["anomaly_type"] == "usage_drop"
        assert "90" in result["description"]  # ~90% drop

    def test_no_drop_with_zero_baseline(self, service):
        baseline = [_make_hourly_row(total=0) for _ in range(3)]
        recent = [_make_hourly_row(total=10) for _ in range(3)]
        result = service._detect_usage_drop(baseline, recent)
        assert result is None

    def test_empty_rows_returns_none(self, service):
        assert service._detect_usage_drop([], []) is None
        assert service._detect_usage_drop([_make_hourly_row()], []) is None

    def test_severity_classification(self, service):
        assert service._usage_drop_severity(85) == "critical"
        assert service._usage_drop_severity(60) == "high"
        assert service._usage_drop_severity(35) == "medium"
        assert service._usage_drop_severity(15) == "low"


class TestErrorSpikeDetection:
    def test_no_spike_when_stable(self, service):
        baseline = [_make_hourly_row(total=100, failure=5) for _ in range(7)]
        recent = [_make_hourly_row(total=100, failure=6) for _ in range(3)]
        result = service._detect_error_spike(baseline, recent)
        assert result is None

    def test_detects_error_spike(self, service):
        baseline = [_make_hourly_row(total=100, failure=2) for _ in range(7)]
        recent = [_make_hourly_row(total=100, failure=30) for _ in range(3)]
        result = service._detect_error_spike(baseline, recent)
        assert result is not None
        assert result["anomaly_type"] == "error_spike"

    def test_no_spike_when_below_min_rate(self, service):
        baseline = [_make_hourly_row(total=100, failure=1) for _ in range(7)]
        recent = [_make_hourly_row(total=100, failure=4) for _ in range(3)]
        result = service._detect_error_spike(baseline, recent)
        assert result is None  # 4% < 5% min rate

    def test_spike_when_baseline_zero_errors(self, service):
        baseline = [_make_hourly_row(total=100, failure=0) for _ in range(7)]
        recent = [_make_hourly_row(total=100, failure=10) for _ in range(3)]
        result = service._detect_error_spike(baseline, recent)
        assert result is not None
        assert result["anomaly_type"] == "error_spike"

    def test_severity_classification(self, service):
        assert service._error_spike_severity(0.55, 10) == "critical"
        assert service._error_spike_severity(0.30, 5) == "high"
        assert service._error_spike_severity(0.12, 3) == "medium"
        assert service._error_spike_severity(0.06, 2) == "low"


class TestLatencySpikeDetection:
    def test_no_spike_when_stable(self, service):
        baseline = [_make_hourly_row(p95=0.5) for _ in range(7)]
        recent = [_make_hourly_row(p95=0.6) for _ in range(3)]
        result = service._detect_latency_spike(baseline, recent)
        assert result is None

    def test_detects_latency_spike(self, service):
        baseline = [_make_hourly_row(p95=0.2) for _ in range(7)]
        recent = [_make_hourly_row(p95=0.8) for _ in range(3)]  # 4× baseline
        result = service._detect_latency_spike(baseline, recent)
        assert result is not None
        assert result["anomaly_type"] == "latency_spike"

    def test_no_spike_with_none_values(self, service):
        baseline = [_make_hourly_row(p95=None) for _ in range(7)]
        recent = [_make_hourly_row(p95=0.5) for _ in range(3)]
        result = service._detect_latency_spike(baseline, recent)
        assert result is None

    def test_severity_classification(self, service):
        assert service._latency_spike_severity(6, 12) == "critical"
        assert service._latency_spike_severity(4, 6) == "high"
        assert service._latency_spike_severity(2.5, 0.5) == "medium"
        assert service._latency_spike_severity(1.5, 0.3) == "low"


class TestDetectAnomalies:
    @patch("mcpgateway.services.anomaly_detection_service.settings")
    def test_detect_anomalies_empty_data(self, mock_settings, service):
        mock_settings.anomaly_baseline_hours = 168
        mock_settings.anomaly_recent_hours = 24

        mock_db = MagicMock()
        mock_db.execute.return_value.all.return_value = []

        result = service.detect_anomalies(mock_db, "tool-123")
        assert result == []

    @patch("mcpgateway.services.anomaly_detection_service.settings")
    def test_detect_all_handles_failures(self, mock_settings, service):
        mock_settings.anomaly_baseline_hours = 168
        mock_settings.anomaly_recent_hours = 24

        mock_db = MagicMock()

        with patch.object(service, "detect_anomalies") as mock_detect:
            mock_detect.side_effect = [
                [{"anomaly_type": "usage_drop", "tool_id": "t1"}],
                Exception("DB error"),
            ]

            mock_db.execute.return_value.all.return_value = [
                ("t1",),
                ("t2",),
            ]
            result = service.detect_all(mock_db)

        assert len(result) == 1


class TestPersistAnomalies:
    @patch("mcpgateway.services.anomaly_detection_service.settings")
    def test_persist_new_anomaly(self, mock_settings, service):
        mock_settings.anomaly_recent_hours = 24
        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = None

        anomalies = [{
            "tool_id": "t1",
            "anomaly_type": "usage_drop",
            "severity": "high",
            "description": "Usage dropped 50%",
            "baseline_value": 100.0,
            "observed_value": 50.0,
        }]

        count = service.persist_anomalies(mock_db, anomalies)

        assert count == 1
        mock_db.add.assert_called_once()

    @patch("mcpgateway.services.anomaly_detection_service.settings")
    def test_skip_duplicate_anomaly(self, mock_settings, service):
        mock_settings.anomaly_recent_hours = 24
        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = MagicMock()

        anomalies = [{
            "tool_id": "t1",
            "anomaly_type": "usage_drop",
            "severity": "high",
            "description": "Usage dropped",
            "baseline_value": 100.0,
            "observed_value": 50.0,
        }]

        count = service.persist_anomalies(mock_db, anomalies)

        assert count == 0


class TestSuggestionGeneration:
    def test_suggestions_for_low_success_rate(self):
        from mcpgateway.services.dashboard_service import DashboardService

        svc = DashboardService()
        dashboard = {
            "overview": {"success_rate": 0.80, "avg_latency_ms": 200, "invocations": 100},
            "quality_signals": {"error_trend": "stable"},
            "retention": {"1d": 0.5},
        }
        suggestions = svc.generate_suggestions(dashboard)
        types = [s["category"] for s in suggestions]
        assert "reliability" in types

    def test_suggestions_for_high_latency(self):
        from mcpgateway.services.dashboard_service import DashboardService

        svc = DashboardService()
        dashboard = {
            "overview": {"success_rate": 0.99, "avg_latency_ms": 8000, "invocations": 100},
            "quality_signals": {"error_trend": "stable"},
            "retention": {"1d": 0.5},
        }
        suggestions = svc.generate_suggestions(dashboard)
        types = [s["category"] for s in suggestions]
        assert "performance" in types

    def test_suggestions_for_degrading_errors(self):
        from mcpgateway.services.dashboard_service import DashboardService

        svc = DashboardService()
        dashboard = {
            "overview": {"success_rate": 0.99, "avg_latency_ms": 100, "invocations": 100},
            "quality_signals": {"error_trend": "degrading"},
            "retention": {"1d": 0.5},
        }
        suggestions = svc.generate_suggestions(dashboard)
        types = [s["category"] for s in suggestions]
        assert "stability" in types

    def test_suggestions_for_low_retention(self):
        from mcpgateway.services.dashboard_service import DashboardService

        svc = DashboardService()
        dashboard = {
            "overview": {"success_rate": 0.99, "avg_latency_ms": 100, "invocations": 100},
            "quality_signals": {"error_trend": "stable"},
            "retention": {"1d": 0.10},
        }
        suggestions = svc.generate_suggestions(dashboard)
        types = [s["category"] for s in suggestions]
        assert "adoption" in types

    def test_no_suggestions_when_healthy(self):
        from mcpgateway.services.dashboard_service import DashboardService

        svc = DashboardService()
        dashboard = {
            "overview": {"success_rate": 0.99, "avg_latency_ms": 100, "invocations": 100},
            "quality_signals": {"error_trend": "stable"},
            "retention": {"1d": 0.5},
        }
        suggestions = svc.generate_suggestions(dashboard)
        assert len(suggestions) == 0

    def test_benchmark_suggestions(self):
        from mcpgateway.services.dashboard_service import DashboardService

        svc = DashboardService()
        dashboard = {
            "overview": {"success_rate": 0.80, "avg_latency_ms": 100, "invocations": 100},
            "quality_signals": {"error_trend": "stable"},
            "retention": {"1d": 0.5},
            "category_benchmarks": {
                "tool_success_rate": 0.80,
                "category_avg_success_rate": 0.95,
                "tool_latency_ms": 3000,
                "category_avg_latency_ms": 1000,
            },
        }
        suggestions = svc.generate_suggestions(dashboard)
        assert len(suggestions) >= 2  # reliability + perf benchmark
