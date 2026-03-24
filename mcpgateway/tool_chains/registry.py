# -*- coding: utf-8 -*-
"""Template registry service for tool chain templates.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from sqlalchemy import or_
from sqlalchemy.orm import Session

from mcpgateway.tool_chains.schemas import ToolChainTemplateDef
from mcpgateway.tool_chains.validator import ToolChainValidator

logger = logging.getLogger(__name__)

BUILTIN_DIR = Path(__file__).parent / "builtin"


class ToolChainRegistryService:
    """Manages tool chain template CRUD, search, fork, and built-in loading."""

    def __init__(self):
        self.validator = ToolChainValidator()

    def create_template(
        self,
        db: Session,
        template_def: ToolChainTemplateDef,
        author: Optional[str] = None,
    ) -> str:
        """Create a new template in the database.

        Returns:
            The new template ID.

        Raises:
            ValueError: If validation fails or name+version already exists.
        """
        from mcpgateway.db import ToolChainTemplate  # pylint: disable=import-outside-toplevel

        errors = self.validator.validate(template_def)
        if errors:
            raise ValueError(f"Template validation failed: {'; '.join(errors)}")

        # Check uniqueness
        existing = (
            db.query(ToolChainTemplate)
            .filter(
                ToolChainTemplate.name == template_def.name,
                ToolChainTemplate.version == template_def.version,
            )
            .first()
        )
        if existing:
            raise ValueError(
                f"Template '{template_def.name}' version '{template_def.version}' already exists"
            )

        yaml_content = yaml.dump(template_def.model_dump(), default_flow_style=False, sort_keys=False)

        row = ToolChainTemplate(
            name=template_def.name,
            version=template_def.version,
            description=template_def.description,
            author=author or template_def.author,
            category=template_def.category,
            tags=template_def.tags,
            template_yaml=yaml_content,
            template_json=template_def.model_dump(),
            visibility="private",
            is_builtin=False,
        )
        db.add(row)
        db.flush()
        return row.id

    def get_template(self, db: Session, template_id: str) -> Optional[Dict[str, Any]]:
        """Get a template by ID."""
        from mcpgateway.db import ToolChainTemplate  # pylint: disable=import-outside-toplevel

        row = db.query(ToolChainTemplate).filter(ToolChainTemplate.id == template_id).first()
        if not row:
            return None
        return self._row_to_dict(row)

    def get_template_by_name(
        self, db: Session, name: str, version: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """Get a template by name (and optional version)."""
        from mcpgateway.db import ToolChainTemplate  # pylint: disable=import-outside-toplevel

        query = db.query(ToolChainTemplate).filter(ToolChainTemplate.name == name)
        if version:
            query = query.filter(ToolChainTemplate.version == version)
        else:
            query = query.order_by(ToolChainTemplate.created_at.desc())
        row = query.first()
        if not row:
            return None
        return self._row_to_dict(row)

    def list_templates(
        self,
        db: Session,
        category: Optional[str] = None,
        tags: Optional[List[str]] = None,
        author: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """List templates with optional filtering."""
        from mcpgateway.db import ToolChainTemplate  # pylint: disable=import-outside-toplevel

        query = db.query(ToolChainTemplate).filter(ToolChainTemplate.enabled == True)  # noqa: E712

        if category:
            query = query.filter(ToolChainTemplate.category == category)
        if author:
            query = query.filter(ToolChainTemplate.author == author)
        if search:
            search_term = f"%{search}%"
            query = query.filter(
                or_(
                    ToolChainTemplate.name.ilike(search_term),
                    ToolChainTemplate.description.ilike(search_term),
                )
            )

        total = query.count()
        rows = query.order_by(ToolChainTemplate.usage_count.desc()).offset(offset).limit(limit).all()

        templates = []
        for row in rows:
            t = self._row_to_dict(row)
            # Filter by tags in Python (JSON column)
            if tags:
                row_tags = row.tags or []
                if not any(tag in row_tags for tag in tags):
                    continue
            templates.append(t)

        return {
            "templates": templates,
            "total_count": total,
            "has_more": offset + limit < total,
        }

    def update_template(
        self,
        db: Session,
        template_id: str,
        updates: Dict[str, Any],
        author: Optional[str] = None,
    ) -> bool:
        """Update a template's fields."""
        from mcpgateway.db import ToolChainTemplate  # pylint: disable=import-outside-toplevel

        row = db.query(ToolChainTemplate).filter(ToolChainTemplate.id == template_id).first()
        if not row:
            return False

        allowed_fields = {"description", "category", "tags", "enabled"}
        for field, value in updates.items():
            if field in allowed_fields:
                setattr(row, field, value)

        db.flush()
        return True

    def delete_template(self, db: Session, template_id: str) -> bool:
        """Delete a template."""
        from mcpgateway.db import ToolChainTemplate  # pylint: disable=import-outside-toplevel

        row = db.query(ToolChainTemplate).filter(ToolChainTemplate.id == template_id).first()
        if not row:
            return False
        db.delete(row)
        db.flush()
        return True

    def fork_template(
        self,
        db: Session,
        template_id: str,
        new_name: str,
        author: str,
    ) -> Optional[str]:
        """Fork a template creating a new copy with a different author."""
        from mcpgateway.db import ToolChainTemplate  # pylint: disable=import-outside-toplevel

        source = db.query(ToolChainTemplate).filter(ToolChainTemplate.id == template_id).first()
        if not source:
            return None

        # Parse the original template
        template_def = ToolChainTemplateDef(**source.template_json)
        template_def_dict = template_def.model_dump()
        template_def_dict["name"] = new_name
        template_def_dict["author"] = author
        new_template = ToolChainTemplateDef(**template_def_dict)

        yaml_content = yaml.dump(new_template.model_dump(), default_flow_style=False, sort_keys=False)

        fork = ToolChainTemplate(
            name=new_name,
            version=source.version,
            description=source.description,
            author=author,
            category=source.category,
            tags=source.tags,
            template_yaml=yaml_content,
            template_json=new_template.model_dump(),
            visibility="private",
            is_builtin=False,
            forked_from=template_id,
        )
        db.add(fork)
        db.flush()
        return fork.id

    def publish_template(
        self,
        db: Session,
        template_id: str,
        visibility: str = "organization",
    ) -> bool:
        """Set template visibility."""
        from mcpgateway.db import ToolChainTemplate  # pylint: disable=import-outside-toplevel

        if visibility not in ("private", "organization", "public"):
            raise ValueError(f"Invalid visibility '{visibility}'")

        row = db.query(ToolChainTemplate).filter(ToolChainTemplate.id == template_id).first()
        if not row:
            return False

        row.visibility = visibility
        db.flush()
        return True

    def increment_usage_count(self, db: Session, template_id: str) -> None:
        """Increment the usage count for a template."""
        from mcpgateway.db import ToolChainTemplate  # pylint: disable=import-outside-toplevel

        row = db.query(ToolChainTemplate).filter(ToolChainTemplate.id == template_id).first()
        if row:
            row.usage_count = (row.usage_count or 0) + 1
            db.flush()

    def load_builtin_templates(self, db: Session) -> int:
        """Load built-in templates from YAML files. Returns count loaded."""
        from mcpgateway.db import ToolChainTemplate  # pylint: disable=import-outside-toplevel

        loaded = 0
        if not BUILTIN_DIR.exists():
            return loaded

        for yaml_file in sorted(BUILTIN_DIR.glob("*.yaml")):
            try:
                with open(yaml_file, "r", encoding="utf-8") as f:
                    raw = yaml.safe_load(f)
                if not raw:
                    continue

                template_def = ToolChainTemplateDef(**raw)

                # Check if already exists
                existing = (
                    db.query(ToolChainTemplate)
                    .filter(
                        ToolChainTemplate.name == template_def.name,
                        ToolChainTemplate.version == template_def.version,
                    )
                    .first()
                )
                if existing:
                    continue

                with open(yaml_file, "r", encoding="utf-8") as f2:
                    yaml_content = f2.read()

                row = ToolChainTemplate(
                    name=template_def.name,
                    version=template_def.version,
                    description=template_def.description,
                    author=template_def.author or "builtin",
                    category=template_def.category,
                    tags=template_def.tags,
                    template_yaml=yaml_content,
                    template_json=template_def.model_dump(),
                    visibility="organization",
                    is_builtin=True,
                )
                db.add(row)
                loaded += 1
            except Exception as e:
                logger.warning(f"Failed to load built-in template {yaml_file.name}: {e}")

        if loaded:
            db.flush()
        return loaded

    def _row_to_dict(self, row: Any) -> Dict[str, Any]:
        """Convert a ToolChainTemplate DB row to a dict."""
        return {
            "id": row.id,
            "name": row.name,
            "version": row.version,
            "description": row.description,
            "author": row.author,
            "category": row.category,
            "tags": row.tags or [],
            "visibility": row.visibility,
            "is_builtin": row.is_builtin,
            "forked_from": row.forked_from,
            "usage_count": row.usage_count,
            "quality_score": row.quality_score,
            "enabled": row.enabled,
            "template_json": row.template_json,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }


# Singleton
_registry_service: Optional[ToolChainRegistryService] = None


def get_tool_chain_registry_service() -> ToolChainRegistryService:
    """Get the singleton registry service instance."""
    global _registry_service
    if _registry_service is None:
        _registry_service = ToolChainRegistryService()
    return _registry_service
