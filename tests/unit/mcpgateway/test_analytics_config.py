# -*- coding: utf-8 -*-
"""Unit tests for analytics ranking configuration settings.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import pytest

from mcpgateway.config import settings


class TestAnalyticsRankingConfig:
    """Tests for analytics ranking configuration defaults."""

    def test_analytics_ranking_enabled_default(self):
        assert settings.analytics_ranking_enabled is True

    def test_analytics_ranking_weight_default(self):
        assert settings.analytics_ranking_weight == 0.4

    def test_analytics_ranking_weight_range(self):
        assert 0.0 <= settings.analytics_ranking_weight <= 1.0

    def test_analytics_ranking_rollout_percentage_default(self):
        assert settings.analytics_ranking_rollout_percentage == 100

    def test_analytics_ranking_rollout_percentage_range(self):
        assert 0 <= settings.analytics_ranking_rollout_percentage <= 100
