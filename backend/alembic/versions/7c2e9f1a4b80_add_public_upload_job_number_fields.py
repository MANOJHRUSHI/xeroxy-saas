"""add_public_upload_job_number_fields

Revision ID: 7c2e9f1a4b80
Revises: 58bdcc01b7b7
Create Date: 2026-12-04 15:52:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "7c2e9f1a4b80"
down_revision: Union[str, Sequence[str], None] = "58bdcc01b7b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("print_jobs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("job_number", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("job_number_date", sa.Date(), nullable=True))
        batch_op.add_column(sa.Column("customer_phone", sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column("status_token_hash", sa.String(length=64), nullable=True))
        batch_op.create_index(batch_op.f("ix_print_jobs_job_number"), ["job_number"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_print_jobs_status_token_hash"),
            ["status_token_hash"],
            unique=True,
        )
        batch_op.create_unique_constraint(
            "uq_print_jobs_shop_date_number",
            ["shop_id", "job_number_date", "job_number"],
        )


def downgrade() -> None:
    with op.batch_alter_table("print_jobs", schema=None) as batch_op:
        batch_op.drop_constraint("uq_print_jobs_shop_date_number", type_="unique")
        batch_op.drop_index(batch_op.f("ix_print_jobs_status_token_hash"))
        batch_op.drop_index(batch_op.f("ix_print_jobs_job_number"))
        batch_op.drop_column("status_token_hash")
        batch_op.drop_column("customer_phone")
        batch_op.drop_column("job_number_date")
        batch_op.drop_column("job_number")
