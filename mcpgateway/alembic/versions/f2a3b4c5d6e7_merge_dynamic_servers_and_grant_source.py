# -*- coding: utf-8 -*-
"""Merge dynamic servers and grant source heads

Revision ID: f2a3b4c5d6e7
Revises: d4e5f6a7b8c9, e1f2a3b4c5d6
Create Date: 2026-03-17

"""

# Standard
from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = "f2a3b4c5d6e7"
down_revision: Union[str, Sequence[str], None] = ("d4e5f6a7b8c9", "e1f2a3b4c5d6")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Merge heads."""


def downgrade() -> None:
    """Downgrade schema."""
