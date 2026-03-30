# -*- coding: utf-8 -*-
"""Unit tests for the AlertingService.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mcpgateway.services.alerting_service import AlertingService


@pytest.fixture
def service():
    return AlertingService()


def _make_anomaly(**overrides):
    defaults = {
        "id": "anomaly-1",
        "tool_id": "t1",
        "anomaly_type": "error_spike",
        "severity": "high",
        "description": "Error rate 30% is 5x baseline (6%)",
        "detected_at": datetime.now(timezone.utc),
        "resolved_at": None,
        "notified": False,
    }
    defaults.update(overrides)
    obj = MagicMock()
    for k, v in defaults.items():
        setattr(obj, k, v)
    return obj


class TestSendAnomalyAlerts:
    @pytest.mark.asyncio
    async def test_no_alerts_when_all_notified(self, service):
        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.all.return_value = []

        result = await service.send_anomaly_alerts(mock_db)
        assert result == 0

    @pytest.mark.asyncio
    @patch("mcpgateway.services.alerting_service.settings")
    async def test_sends_slack_alert(self, mock_settings, service):
        mock_settings.alerting_slack_webhook_url = "https://hooks.slack.com/test"
        mock_settings.alerting_email_enabled = False

        anomaly = _make_anomaly()
        mock_tool = MagicMock()
        mock_tool.id = "t1"
        mock_tool.name = "my-tool"

        mock_db = MagicMock()
        # First call: unnotified anomalies; second call: tools
        mock_db.query.return_value.filter.return_value.all.side_effect = [
            [anomaly],
            [mock_tool],
        ]

        with patch.object(service, "_post_slack_message", new_callable=AsyncMock) as mock_post:
            result = await service.send_anomaly_alerts(mock_db)

        assert result == 1
        assert anomaly.notified is True
        mock_post.assert_awaited_once()

    @pytest.mark.asyncio
    @patch("mcpgateway.services.alerting_service.settings")
    async def test_handles_slack_failure_gracefully(self, mock_settings, service):
        mock_settings.alerting_slack_webhook_url = "https://hooks.slack.com/test"
        mock_settings.alerting_email_enabled = False

        anomaly = _make_anomaly()
        mock_tool = MagicMock()
        mock_tool.id = "t1"
        mock_tool.name = "my-tool"

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.all.side_effect = [
            [anomaly],
            [mock_tool],
        ]

        with patch.object(
            service, "_post_slack_message", new_callable=AsyncMock, side_effect=Exception("Network error")
        ):
            result = await service.send_anomaly_alerts(mock_db)

        assert result == 0


class TestSlackFormatting:
    def test_anomaly_slack_message_format(self, service):
        anomaly = _make_anomaly()
        msg = service._format_anomaly_slack_message(anomaly, "my-tool")

        assert "my-tool" in msg["text"]
        assert "blocks" in msg
        assert any("error_spike" in str(b) for b in msg["blocks"])

    def test_issue_slack_message_format(self, service):
        msg = service._format_issue_slack_message("my-tool", "error", "crashes often", "high")

        assert "my-tool" in msg["text"]
        assert "Issue Report" in msg["blocks"][0]["text"]["text"]


class TestIssueNotification:
    @pytest.mark.asyncio
    @patch("mcpgateway.services.alerting_service.settings")
    async def test_send_issue_notification(self, mock_settings, service):
        mock_settings.alerting_slack_webhook_url = "https://hooks.slack.com/test"

        mock_db = MagicMock()
        mock_tool = MagicMock()
        mock_tool.name = "my-tool"
        mock_db.query.return_value.filter.return_value.first.return_value = mock_tool

        with patch.object(service, "_post_slack_message", new_callable=AsyncMock):
            result = await service.send_issue_notification(
                mock_db, "t1", "error", "crashes", "high"
            )

        assert result is True

    @pytest.mark.asyncio
    @patch("mcpgateway.services.alerting_service.settings")
    async def test_no_notification_without_webhook(self, mock_settings, service):
        mock_settings.alerting_slack_webhook_url = None

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = MagicMock(name="tool")

        result = await service.send_issue_notification(
            mock_db, "t1", "error", "test", "low"
        )

        assert result is False
