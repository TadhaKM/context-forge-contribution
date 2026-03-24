# -*- coding: utf-8 -*-
"""Unit tests for ToolRankingScore and SearchEvent DB models.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import pytest

from mcpgateway.db import SearchEvent, ToolRankingScore


class TestToolRankingScoreModel:
    """Tests for the ToolRankingScore ORM model."""

    def test_tablename(self):
        assert ToolRankingScore.__tablename__ == "tool_ranking_scores"

    def test_has_expected_columns(self):
        cols = {c.name for c in ToolRankingScore.__table__.columns}
        expected = {
            "id", "tool_id", "composite_score",
            "popularity_score", "success_rate_score", "latency_score",
            "recency_score", "trend_score", "rating_score",
            "popularity_weight", "success_rate_weight", "latency_weight",
            "recency_weight", "trend_weight", "rating_weight",
            "category", "computed_at",
        }
        assert expected.issubset(cols)

    def test_composite_score_column_default(self):
        col = ToolRankingScore.__table__.c.composite_score
        assert col.default.arg == 0.0

    def test_rating_score_column_default(self):
        col = ToolRankingScore.__table__.c.rating_score
        assert col.default.arg == 0.5

    def test_popularity_weight_column_default(self):
        col = ToolRankingScore.__table__.c.popularity_weight
        assert col.default.arg == 0.25

    def test_category_nullable(self):
        col = ToolRankingScore.__table__.c.category
        assert col.nullable is True

    def test_tool_id_unique(self):
        col = ToolRankingScore.__table__.c.tool_id
        assert col.unique is True

    def test_custom_scores_set(self):
        ranking = ToolRankingScore(
            tool_id="t1",
            composite_score=0.85,
            popularity_score=0.9,
            category="data",
        )
        assert ranking.composite_score == 0.85
        assert ranking.category == "data"

    def test_indexes_exist(self):
        index_names = {idx.name for idx in ToolRankingScore.__table__.indexes}
        assert "ix_tool_ranking_scores_composite" in index_names
        assert "ix_tool_ranking_scores_category" in index_names


class TestSearchEventModel:
    """Tests for the SearchEvent ORM model."""

    def test_tablename(self):
        assert SearchEvent.__tablename__ == "search_events"

    def test_has_expected_columns(self):
        cols = {c.name for c in SearchEvent.__table__.columns}
        expected = {"id", "query", "user_email", "ranking_method", "result_count", "timestamp"}
        assert expected.issubset(cols)

    def test_ranking_method_column_default(self):
        col = SearchEvent.__table__.c.ranking_method
        assert col.default.arg == "baseline"

    def test_result_count_column_default(self):
        col = SearchEvent.__table__.c.result_count
        assert col.default.arg == 0

    def test_user_email_nullable(self):
        col = SearchEvent.__table__.c.user_email
        assert col.nullable is True

    def test_custom_fields(self):
        event = SearchEvent(
            query="weather tools",
            user_email="user@test.com",
            ranking_method="analytics",
            result_count=5,
        )
        assert event.query == "weather tools"
        assert event.user_email == "user@test.com"
        assert event.ranking_method == "analytics"
        assert event.result_count == 5

    def test_indexes_exist(self):
        index_names = {idx.name for idx in SearchEvent.__table__.indexes}
        assert "ix_search_events_timestamp" in index_names
        assert "ix_search_events_ranking_method" in index_names
