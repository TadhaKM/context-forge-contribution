# -*- coding: utf-8 -*-
"""Location: ./mcpgateway/services/agent_embedding_service.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

Agent Embedding Service for generating and storing A2A agent embeddings.

This service transforms registered A2A agent metadata (descriptions,
capabilities, skills) into searchable embedding vectors. It reuses the
existing EmbeddingService for vector generation and mirrors the patterns
established by the tool embedding pipeline.
"""

# Standard
import asyncio
import logging
from typing import Any, Dict, List, Optional

# Third-Party
from sqlalchemy.orm import Session

# First-Party
from mcpgateway.config import settings

logger = logging.getLogger(__name__)


class AgentEmbeddingService:
    """Service for generating and storing A2A agent embedding vectors.

    Wraps the existing EmbeddingService to handle agent-specific text
    preparation, composite embedding generation, and database persistence.
    """

    def __init__(self):
        self._embedding_service = None

    def _get_embedding_service(self):
        """Lazy-load the EmbeddingService to avoid circular imports."""
        if self._embedding_service is None:
            from mcpgateway.services.embedding_service import EmbeddingService  # pylint: disable=import-outside-toplevel

            self._embedding_service = EmbeddingService()
        return self._embedding_service

    def prepare_agent_text(self, agent_data: dict) -> str:
        """Convert agent metadata into a searchable text representation.

        Args:
            agent_data: Dict with keys: name, description, capabilities, tags, agent_type.

        Returns:
            Pipe-separated text string suitable for embedding.
        """
        parts = []

        name = agent_data.get("name", "")
        if name:
            parts.append(name)

        description = agent_data.get("description", "")
        if description:
            parts.append(description)

        capabilities = agent_data.get("capabilities")
        if capabilities:
            cap_text = self.prepare_capability_text(capabilities)
            if cap_text:
                parts.append(f"capabilities: {cap_text}")

        skills = agent_data.get("skills")
        if skills:
            skills_text = self.prepare_skills_text(skills)
            if skills_text:
                parts.append(f"skills: {skills_text}")

        tags = agent_data.get("tags")
        if tags:
            tag_strs = []
            for tag in tags:
                if isinstance(tag, dict):
                    tag_strs.append(tag.get("id") or tag.get("label", str(tag)))
                else:
                    tag_strs.append(str(tag))
            if tag_strs:
                parts.append(f"tags: {', '.join(tag_strs)}")

        agent_type = agent_data.get("agent_type")
        if agent_type:
            parts.append(f"type: {agent_type}")

        return " | ".join(parts) if parts else ""

    def prepare_capability_text(self, capabilities: Dict[str, Any]) -> str:
        """Flatten a capabilities dict into a searchable string.

        Args:
            capabilities: Agent capabilities dict (e.g. {"chat": true, "tools": ["search"]}).

        Returns:
            Flattened string representation.
        """
        if not capabilities or not isinstance(capabilities, dict):
            return ""

        parts = []
        for key, value in capabilities.items():
            if isinstance(value, bool):
                if value:
                    parts.append(key)
            elif isinstance(value, list):
                items = ", ".join(str(v) for v in value)
                parts.append(f"{key}: {items}")
            elif isinstance(value, dict):
                sub_parts = ", ".join(f"{k}={v}" for k, v in value.items())
                parts.append(f"{key}: {sub_parts}")
            else:
                parts.append(f"{key}: {value}")

        return ", ".join(parts)

    def prepare_skills_text(self, skills: List[Any]) -> str:
        """Flatten a skills list into a searchable string.

        Args:
            skills: List of skill strings or dicts.

        Returns:
            Comma-separated string of skill names.
        """
        if not skills or not isinstance(skills, list):
            return ""

        skill_strs = []
        for skill in skills:
            if isinstance(skill, dict):
                skill_strs.append(skill.get("name") or skill.get("id", str(skill)))
            else:
                skill_strs.append(str(skill))

        return ", ".join(skill_strs)

    async def embed_agent(self, agent_data: dict) -> List[float]:
        """Generate a single embedding vector for an agent.

        Args:
            agent_data: Dict with agent metadata.

        Returns:
            Embedding vector as list of floats.

        Raises:
            ValueError: If agent_data is invalid.
            RuntimeError: If embedding generation fails.
        """
        if not isinstance(agent_data, dict):
            raise ValueError("Agent data must be a dictionary")

        if not agent_data.get("name"):
            raise ValueError("Agent data must include 'name'")

        agent_text = self.prepare_agent_text(agent_data)
        if not agent_text.strip():
            raise ValueError("Agent text is empty after preparation")

        service = self._get_embedding_service()
        try:
            return await service.embed_text(agent_text)
        except Exception as e:
            raise RuntimeError(f"Agent embedding failed: {e}") from e

    async def embed_agent_from_db(self, agent) -> List[float]:
        """Generate embedding for an agent from its database object.

        Args:
            agent: A2AAgent ORM instance.

        Returns:
            Embedding vector.
        """
        agent_data = {
            "name": agent.name,
            "description": agent.description or "",
            "capabilities": agent.capabilities if agent.capabilities else {},
            "tags": agent.tags if agent.tags else [],
            "agent_type": agent.agent_type or "generic",
        }

        # Extract skills from capabilities or config if present
        skills = []
        if agent.capabilities and isinstance(agent.capabilities, dict):
            skills = agent.capabilities.get("skills", [])
        if agent.config and isinstance(agent.config, dict):
            config_skills = agent.config.get("skills", [])
            if config_skills:
                skills = skills + config_skills
        if skills:
            agent_data["skills"] = skills

        return await self.embed_agent(agent_data)

    async def embed_agent_composite(
        self,
        agent,
        weights: Optional[Dict[str, float]] = None,
    ) -> Dict[str, Any]:
        """Generate separate description and capability embeddings.

        Args:
            agent: A2AAgent ORM instance.
            weights: Optional dict with 'description' and 'capability' weights
                     (used for logging/metadata, not for the embedding itself).

        Returns:
            Dict with keys: description_embedding, capability_embedding,
            capabilities, skills, agent_name.
        """
        if weights is None:
            weights = {
                "description": settings.a2a_discovery_description_weight,
                "capability": settings.a2a_discovery_capability_weight,
            }

        service = self._get_embedding_service()

        # Description embedding: name + description + tags + type
        desc_parts = [agent.name]
        if agent.description:
            desc_parts.append(agent.description)
        if agent.tags:
            tag_strs = []
            for tag in (agent.tags or []):
                if isinstance(tag, dict):
                    tag_strs.append(tag.get("id") or tag.get("label", str(tag)))
                else:
                    tag_strs.append(str(tag))
            if tag_strs:
                desc_parts.append(f"tags: {', '.join(tag_strs)}")
        if agent.agent_type:
            desc_parts.append(f"type: {agent.agent_type}")
        desc_text = " | ".join(desc_parts)
        description_embedding = await service.embed_text(desc_text)

        # Capability embedding: capabilities + skills
        capability_embedding = None
        capabilities = agent.capabilities if agent.capabilities else {}
        skills = []
        if isinstance(capabilities, dict):
            skills = capabilities.get("skills", [])
        if agent.config and isinstance(agent.config, dict):
            config_skills = agent.config.get("skills", [])
            if config_skills:
                skills = skills + config_skills

        cap_text = self.prepare_capability_text(capabilities)
        skills_text = self.prepare_skills_text(skills)
        combined_cap_parts = []
        if cap_text:
            combined_cap_parts.append(cap_text)
        if skills_text:
            combined_cap_parts.append(f"skills: {skills_text}")

        if combined_cap_parts and settings.a2a_discovery_embed_capabilities:
            combined_cap_text = " | ".join(combined_cap_parts)
            try:
                capability_embedding = await service.embed_text(combined_cap_text)
            except Exception:
                logger.warning("Failed to generate capability embedding for agent %s", agent.name)

        return {
            "description_embedding": description_embedding,
            "capability_embedding": capability_embedding,
            "capabilities": capabilities,
            "skills": skills if skills else None,
            "agent_name": agent.name,
        }

    def store_agent_embedding(
        self,
        db: Session,
        agent_id: str,
        description_embedding: List[float],
        capability_embedding: Optional[List[float]],
        model_name: str,
        agent_name: str,
        capabilities: Optional[Dict[str, Any]] = None,
        skills: Optional[List[str]] = None,
    ):
        """Store or update an agent embedding in the database.

        Args:
            db: Database session.
            agent_id: A2A agent ID.
            description_embedding: Description embedding vector.
            capability_embedding: Optional capability embedding vector.
            model_name: Name of the embedding model used.
            agent_name: Agent name for denormalized storage.
            capabilities: Agent capabilities dict.
            skills: Agent skills list.

        Returns:
            AgentEmbedding ORM instance.

        Raises:
            ValueError: If embedding is invalid.
            RuntimeError: If database operation fails.
        """
        from mcpgateway.db import AgentEmbedding  # pylint: disable=import-outside-toplevel

        if not description_embedding or not isinstance(description_embedding, list):
            raise ValueError("Description embedding must be a non-empty list")

        try:
            existing = db.query(AgentEmbedding).filter(AgentEmbedding.agent_id == agent_id).first()

            if existing:
                existing.description_embedding = description_embedding
                existing.capability_embedding = capability_embedding
                existing.model_name = model_name
                existing.agent_name = agent_name
                existing.capabilities = capabilities
                existing.skills = skills
                db.commit()
                db.refresh(existing)
                logger.info("Updated embedding for agent %s", agent_id)
                return existing
            else:
                db_embedding = AgentEmbedding(
                    agent_id=agent_id,
                    agent_name=agent_name,
                    description_embedding=description_embedding,
                    capability_embedding=capability_embedding,
                    model_name=model_name,
                    capabilities=capabilities,
                    skills=skills,
                )
                db.add(db_embedding)
                db.commit()
                db.refresh(db_embedding)
                logger.info("Created embedding for agent %s", agent_id)
                return db_embedding

        except Exception as e:
            db.rollback()
            logger.error("Failed to store embedding for agent %s: %s", agent_id, e)
            raise RuntimeError(f"Database operation failed: {e}") from e

    async def embed_and_store_agent(self, db: Session, agent) -> Any:
        """Generate composite embeddings and store them for an agent.

        Args:
            db: Database session.
            agent: A2AAgent ORM instance.

        Returns:
            AgentEmbedding ORM instance.
        """
        composite = await self.embed_agent_composite(agent)

        return self.store_agent_embedding(
            db=db,
            agent_id=agent.id,
            description_embedding=composite["description_embedding"],
            capability_embedding=composite["capability_embedding"],
            model_name=self._get_embedding_service()._model_name,
            agent_name=composite["agent_name"],
            capabilities=composite["capabilities"],
            skills=composite["skills"],
        )

    def delete_agent_embedding(self, db: Session, agent_id: str) -> bool:
        """Delete stored embedding for an agent.

        Args:
            db: Database session.
            agent_id: A2A agent ID.

        Returns:
            True if deleted, False if not found.
        """
        from mcpgateway.db import AgentEmbedding  # pylint: disable=import-outside-toplevel

        existing = db.query(AgentEmbedding).filter(AgentEmbedding.agent_id == agent_id).first()
        if existing:
            db.delete(existing)
            db.commit()
            logger.info("Deleted embedding for agent %s", agent_id)
            return True
        logger.warning("No embedding found for agent %s", agent_id)
        return False


# ---------------------------------------------------------------------------
# Module-level convenience functions
# ---------------------------------------------------------------------------


async def index_agent_fire_and_forget(agent_id: str) -> None:
    """Index a single agent's embedding in the background.

    Creates its own DB session so it can run as a fire-and-forget
    asyncio.create_task() without affecting the caller's latency.

    Args:
        agent_id: Primary key of the agent to index.
    """
    from mcpgateway.db import A2AAgent as DbA2AAgent, SessionLocal  # pylint: disable=import-outside-toplevel

    db = SessionLocal()
    try:
        agent = db.query(DbA2AAgent).filter(DbA2AAgent.id == agent_id).first()
        if agent is None:
            logger.warning("index_agent_fire_and_forget: agent %s not found", agent_id)
            return

        service = AgentEmbeddingService()
        await service.embed_and_store_agent(db, agent)
        logger.info("Successfully indexed embedding for agent %s", agent_id)
    except Exception:
        logger.exception("Failed to index embedding for agent %s", agent_id)
    finally:
        db.close()


async def reindex_all_agents(db: Session) -> Dict[str, int]:
    """Re-index embeddings for every enabled A2A agent in the database.

    Args:
        db: An open SQLAlchemy session.

    Returns:
        Dict with keys: total, succeeded, failed.
    """
    from mcpgateway.db import A2AAgent as DbA2AAgent  # pylint: disable=import-outside-toplevel

    agents = db.query(DbA2AAgent).filter(DbA2AAgent.enabled.is_(True)).all()
    total = len(agents)
    succeeded = 0
    failed = 0

    service = AgentEmbeddingService()

    for agent in agents:
        try:
            await service.embed_and_store_agent(db, agent)
            succeeded += 1
        except Exception:
            logger.exception("Failed to index agent %s (%s)", agent.id, agent.name)
            failed += 1

    return {"total": total, "succeeded": succeeded, "failed": failed}
