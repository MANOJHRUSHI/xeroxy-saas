"""add_file_delete_attempts_and_cleanup_index

Revision ID: 9e4a1b2c3d4e
Revises: 7c2e9f1a4b80
Create Date: 2026-12-13 21:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9e4a1b2c3d4e"
down_revision: Union[str, Sequence[str], None] = "7c2e9f1a4b80"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("print_jobs", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "file_delete_attempts",
                sa.Integer(),
                server_default="0",
                nullable=False,
            )
        )
        batch_op.create_index(
            "ix_print_jobs_file_deleted_status",
            ["file_deleted", "status"],
            unique=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("print_jobs", schema=None) as batch_op:
        batch_op.drop_index("ix_print_jobs_file_deleted_status")
        batch_op.drop_column("file_delete_attempts")
