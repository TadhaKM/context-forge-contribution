# -*- coding: utf-8 -*-
"""Alerting Service for anomaly notifications via Slack and email.

Sends alerts for high/critical severity anomalies that have not yet been notified.
Supports Slack webhook and optional email delivery.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from mcpgateway.config import settings

logger = logging.getLogger(__name__)


class AlertingService:
    """Sends anomaly alerts via configured channels (Slack, email)."""

    async def send_anomaly_alerts(self, db: Session) -> int:
        """Send alerts for all unnotified high/critical anomalies.

        Returns the number of alerts sent.
        """
        from mcpgateway.db import Tool, UsageAnomaly  # pylint: disable=import-outside-toplevel

        unnotified = (
            db.query(UsageAnomaly)
            .filter(
                UsageAnomaly.notified.is_(False),
                UsageAnomaly.severity.in_(["high", "critical"]),
                UsageAnomaly.resolved_at.is_(None),
            )
            .all()
        )

        if not unnotified:
            return 0

        # Batch-fetch tool names
        tool_ids = list({a.tool_id for a in unnotified})
        tools = {
            t.id: t
            for t in db.query(Tool).filter(Tool.id.in_(tool_ids)).all()
        }

        sent = 0
        for anomaly in unnotified:
            tool = tools.get(anomaly.tool_id)
            tool_name = tool.name if tool else anomaly.tool_id

            try:
                if settings.alerting_slack_webhook_url:
                    await self._send_slack_alert(anomaly, tool_name)

                if settings.alerting_email_enabled and tool:
                    owner_email = getattr(tool, "owner_email", None) or getattr(tool, "team_id", None)
                    if owner_email:
                        await self._send_email_alert(anomaly, tool_name, owner_email)

                anomaly.notified = True
                sent += 1
            except Exception as e:
                logger.warning(f"Failed to send alert for anomaly {anomaly.id}: {e}")

        if sent:
            db.flush()

        logger.info(f"Sent {sent} anomaly alerts")
        return sent

    async def send_issue_notification(
        self, db: Session, tool_id: str, issue_type: str, description: str, severity: str
    ) -> bool:
        """Send notification about a new tool issue report."""
        from mcpgateway.db import Tool  # pylint: disable=import-outside-toplevel

        tool = db.query(Tool).filter(Tool.id == tool_id).first()
        tool_name = tool.name if tool else tool_id

        if settings.alerting_slack_webhook_url:
            message = self._format_issue_slack_message(tool_name, issue_type, description, severity)
            try:
                await self._post_slack_message(message)
                return True
            except Exception as e:
                logger.warning(f"Failed to send issue notification: {e}")

        return False

    # ------------------------------------------------------------------
    # Slack integration
    # ------------------------------------------------------------------

    async def _send_slack_alert(self, anomaly: Any, tool_name: str) -> None:
        """Send a single anomaly alert to Slack."""
        message = self._format_anomaly_slack_message(anomaly, tool_name)
        await self._post_slack_message(message)

    async def _post_slack_message(self, payload: Dict[str, Any]) -> None:
        """Post a message to the configured Slack webhook."""
        import httpx  # pylint: disable=import-outside-toplevel

        webhook_url = settings.alerting_slack_webhook_url
        if not webhook_url:
            return

        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(webhook_url, json=payload)
            resp.raise_for_status()

    def _format_anomaly_slack_message(self, anomaly: Any, tool_name: str) -> Dict[str, Any]:
        """Format an anomaly as a Slack message payload."""
        severity_emoji = {
            "critical": ":red_circle:",
            "high": ":large_orange_circle:",
            "medium": ":large_yellow_circle:",
            "low": ":white_circle:",
        }
        emoji = severity_emoji.get(anomaly.severity, ":warning:")

        return {
            "text": f"{emoji} *Anomaly Detected* — {tool_name}",
            "blocks": [
                {
                    "type": "header",
                    "text": {
                        "type": "plain_text",
                        "text": f"Anomaly: {tool_name}",
                    },
                },
                {
                    "type": "section",
                    "fields": [
                        {"type": "mrkdwn", "text": f"*Type:*\n{anomaly.anomaly_type}"},
                        {"type": "mrkdwn", "text": f"*Severity:*\n{anomaly.severity.upper()}"},
                        {"type": "mrkdwn", "text": f"*Description:*\n{anomaly.description}"},
                        {"type": "mrkdwn", "text": f"*Detected:*\n{anomaly.detected_at.isoformat()}"},
                    ],
                },
            ],
        }

    def _format_issue_slack_message(
        self, tool_name: str, issue_type: str, description: str, severity: str
    ) -> Dict[str, Any]:
        """Format a tool issue report as a Slack message."""
        return {
            "text": f":memo: *Issue Reported* — {tool_name}",
            "blocks": [
                {
                    "type": "header",
                    "text": {
                        "type": "plain_text",
                        "text": f"Issue Report: {tool_name}",
                    },
                },
                {
                    "type": "section",
                    "fields": [
                        {"type": "mrkdwn", "text": f"*Type:*\n{issue_type}"},
                        {"type": "mrkdwn", "text": f"*Severity:*\n{severity}"},
                        {"type": "mrkdwn", "text": f"*Description:*\n{description[:500]}"},
                    ],
                },
            ],
        }

    # ------------------------------------------------------------------
    # Email integration
    # ------------------------------------------------------------------

    async def _send_email_alert(self, anomaly: Any, tool_name: str, recipient: str) -> None:
        """Send an anomaly alert via email (placeholder for SMTP integration)."""
        logger.info(
            f"Email alert would be sent to {recipient}: "
            f"{anomaly.anomaly_type} on {tool_name} ({anomaly.severity})"
        )


# Singleton
_alerting_service: Optional[AlertingService] = None


def get_alerting_service() -> AlertingService:
    """Get the singleton AlertingService instance."""
    global _alerting_service
    if _alerting_service is None:
        _alerting_service = AlertingService()
    return _alerting_service
