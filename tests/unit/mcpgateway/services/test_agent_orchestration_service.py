# -*- coding: utf-8 -*-
"""Unit tests for the Agent Orchestration Service."""

# Standard
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

# Third-Party
import pytest

# First-Party
from mcpgateway.services.agent_orchestration_service import AgentOrchestrationService


def _mock_get_db():
    db = MagicMock()
    yield db


class TestExecuteSequential:
    """Tests for sequential execution."""

    @pytest.mark.asyncio
    async def test_single_step_success(self):
        service = AgentOrchestrationService()
        service.a2a_service = MagicMock()
        service.a2a_service.invoke_agent = AsyncMock(return_value={"answer": "42"})

        with patch("mcpgateway.services.agent_orchestration_service.get_db", _mock_get_db):
            result = await service.execute(
                steps=[{"agent_name": "bot", "task": "question"}],
                execution_mode="sequential",
            )

        assert result["success"] is True
        assert len(result["steps"]) == 1
        assert result["steps"][0]["result"] == {"answer": "42"}

    @pytest.mark.asyncio
    async def test_sequential_stops_on_failure(self):
        service = AgentOrchestrationService()
        service.a2a_service = MagicMock()
        service.a2a_service.invoke_agent = AsyncMock(
            side_effect=[Exception("fail"), {"ok": True}]
        )

        with patch("mcpgateway.services.agent_orchestration_service.get_db", _mock_get_db):
            result = await service.execute(
                steps=[
                    {"agent_name": "bot1", "task": "step1"},
                    {"agent_name": "bot2", "task": "step2"},
                ],
                execution_mode="sequential",
            )

        assert result["success"] is False
        assert len(result["steps"]) == 1  # stopped after first failure

    @pytest.mark.asyncio
    async def test_output_mapping(self):
        service = AgentOrchestrationService()
        service.a2a_service = MagicMock()

        call_count = 0

        async def mock_invoke(db, agent_name, parameters, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return {"city": "Paris"}
            return {"forecast": "sunny", "input_city": parameters.get("location")}

        service.a2a_service.invoke_agent = mock_invoke

        with patch("mcpgateway.services.agent_orchestration_service.get_db", _mock_get_db):
            result = await service.execute(
                steps=[
                    {"step_id": "s1", "agent_name": "geo", "task": "locate"},
                    {
                        "step_id": "s2",
                        "agent_name": "weather",
                        "task": "forecast",
                        "output_mapping": {"location": "s1.city"},
                    },
                ],
                execution_mode="sequential",
            )

        assert result["success"] is True
        assert len(result["steps"]) == 2


class TestExecuteParallel:
    """Tests for parallel execution."""

    @pytest.mark.asyncio
    async def test_parallel_all_succeed(self):
        service = AgentOrchestrationService()
        service.a2a_service = MagicMock()
        service.a2a_service.invoke_agent = AsyncMock(return_value={"ok": True})

        with patch("mcpgateway.services.agent_orchestration_service.get_db", _mock_get_db):
            result = await service.execute(
                steps=[
                    {"agent_name": "bot1", "task": "task1"},
                    {"agent_name": "bot2", "task": "task2"},
                ],
                execution_mode="parallel",
            )

        assert result["success"] is True
        assert len(result["steps"]) == 2

    @pytest.mark.asyncio
    async def test_parallel_partial_failure(self):
        service = AgentOrchestrationService()
        service.a2a_service = MagicMock()
        service.a2a_service.invoke_agent = AsyncMock(
            side_effect=[{"ok": True}, Exception("fail")]
        )

        with patch("mcpgateway.services.agent_orchestration_service.get_db", _mock_get_db):
            result = await service.execute(
                steps=[
                    {"agent_name": "bot1", "task": "task1"},
                    {"agent_name": "bot2", "task": "task2"},
                ],
                execution_mode="parallel",
            )

        assert result["success"] is False
        successful = [s for s in result["steps"] if s["success"]]
        failed = [s for s in result["steps"] if not s["success"]]
        assert len(successful) == 1
        assert len(failed) == 1


class TestExecuteDAG:
    """Tests for DAG-based execution."""

    @pytest.mark.asyncio
    async def test_dag_simple_chain(self):
        service = AgentOrchestrationService()
        service.a2a_service = MagicMock()
        service.a2a_service.invoke_agent = AsyncMock(return_value={"done": True})

        with patch("mcpgateway.services.agent_orchestration_service.get_db", _mock_get_db):
            result = await service.execute(
                steps=[
                    {"step_id": "a", "agent_name": "bot1", "task": "t1"},
                    {"step_id": "b", "agent_name": "bot2", "task": "t2", "depends_on": ["a"]},
                ],
                execution_mode="dag",
            )

        assert result["success"] is True
        assert len(result["steps"]) == 2

    @pytest.mark.asyncio
    async def test_dag_independent_steps_parallel(self):
        service = AgentOrchestrationService()
        service.a2a_service = MagicMock()
        service.a2a_service.invoke_agent = AsyncMock(return_value={"ok": True})

        with (
            patch("mcpgateway.services.agent_orchestration_service.get_db", _mock_get_db),
            patch("mcpgateway.services.agent_orchestration_service.settings") as mock_settings,
        ):
            mock_settings.a2a_orchestration_max_steps = 10
            mock_settings.a2a_orchestration_parallel_execution = True
            mock_settings.a2a_delegation_timeout = 60
            result = await service.execute(
                steps=[
                    {"step_id": "a", "agent_name": "bot1", "task": "t1"},
                    {"step_id": "b", "agent_name": "bot2", "task": "t2"},
                    {"step_id": "c", "agent_name": "bot3", "task": "t3", "depends_on": ["a", "b"]},
                ],
                execution_mode="dag",
            )

        assert result["success"] is True
        assert len(result["steps"]) == 3


class TestAggregateResults:
    """Tests for result aggregation."""

    def test_all_successful(self):
        service = AgentOrchestrationService()
        results = [
            {"step_id": "s1", "success": True, "result": {"a": 1}},
            {"step_id": "s2", "success": True, "result": {"b": 2}},
        ]
        agg = service._aggregate_results(results)
        assert agg["total_steps"] == 2
        assert agg["successful_steps"] == 2
        assert agg["failed_steps"] == 0

    def test_partial_failure(self):
        service = AgentOrchestrationService()
        results = [
            {"step_id": "s1", "success": True, "result": {"a": 1}},
            {"step_id": "s2", "success": False, "result": None},
        ]
        agg = service._aggregate_results(results)
        assert agg["successful_steps"] == 1
        assert agg["failed_steps"] == 1

    def test_empty_results(self):
        service = AgentOrchestrationService()
        agg = service._aggregate_results([])
        assert agg["total_steps"] == 0


class TestUnknownExecutionMode:
    """Test unknown execution mode handling."""

    @pytest.mark.asyncio
    async def test_unknown_mode(self):
        service = AgentOrchestrationService()
        result = await service.execute(
            steps=[{"agent_name": "bot", "task": "t"}],
            execution_mode="unknown_mode",
        )
        assert result["success"] is False
        assert "Unknown" in result["aggregated_result"]["error"]


class TestTimeout:
    """Tests for step timeout."""

    @pytest.mark.asyncio
    async def test_step_timeout(self):
        service = AgentOrchestrationService()
        service.a2a_service = MagicMock()

        async def slow_invoke(*args, **kwargs):
            await asyncio.sleep(10)
            return {}

        service.a2a_service.invoke_agent = slow_invoke

        with patch("mcpgateway.services.agent_orchestration_service.get_db", _mock_get_db):
            result = await service.execute(
                steps=[{"agent_name": "slow-bot", "task": "t", "timeout": 0.01}],
                execution_mode="sequential",
            )

        assert result["success"] is False
        assert "Timed out" in result["steps"][0]["error"]
