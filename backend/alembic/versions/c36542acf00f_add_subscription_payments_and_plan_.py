"""add_subscription_payments_and_plan_limits

Revision ID: c36542acf00f
Revises: 9bc8bb60bd41
Create Date: 2026-12-03 16:00:31.929344

"""
from decimal import Decimal
from typing import Sequence, Union
import uuid

from alembic import op
import sqlalchemy as sa


revision: str = 'c36542acf00f'
down_revision: Union[str, Sequence[str], None] = '9bc8bb60bd41'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'subscription_payments',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('shop_id', sa.Uuid(), nullable=False),
        sa.Column('plan_id', sa.Uuid(), nullable=False),
        sa.Column('plan_code', sa.String(length=32), nullable=False),
        sa.Column('amount_paise', sa.Integer(), nullable=False),
        sa.Column('currency', sa.String(length=8), nullable=False),
        sa.Column('provider', sa.String(length=32), nullable=False),
        sa.Column('provider_order_id', sa.String(length=128), nullable=True),
        sa.Column('provider_payment_id', sa.String(length=128), nullable=True),
        sa.Column(
            'status',
            sa.Enum('CREATED', 'PAID', 'FAILED', name='subscriptionpaymentstatus', native_enum=False, length=24),
            nullable=False,
        ),
        sa.Column('billing_period_days', sa.Integer(), nullable=False),
        sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
        sa.ForeignKeyConstraint(['plan_id'], ['plans.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('provider_payment_id'),
    )
    with op.batch_alter_table('subscription_payments', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_subscription_payments_plan_id'), ['plan_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_subscription_payments_provider_order_id'), ['provider_order_id'], unique=True)
        batch_op.create_index(batch_op.f('ix_subscription_payments_shop_id'), ['shop_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_subscription_payments_status'), ['status'], unique=False)

    # Add new columns to plans safely (backfilling existing seeded rows before NOT NULL)
    with op.batch_alter_table('plans', schema=None) as batch_op:
        batch_op.add_column(sa.Column('code', sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column('price_paise', sa.Integer(), server_default='0', nullable=False))
        batch_op.add_column(sa.Column('billing_period_days', sa.Integer(), server_default='30', nullable=False))
        batch_op.add_column(sa.Column('max_jobs_per_month', sa.Integer(), nullable=True))

    op.execute(
        """
        UPDATE plans
        SET
            code = name,
            price_paise = CAST(price_inr * 100 AS INTEGER),
            billing_period_days = CASE
                WHEN period = 'trial' THEN 3
                WHEN period = 'yearly' THEN 365
                ELSE 30
            END,
            max_jobs_per_month = max_orders_per_month,
            is_active = false
        """
    )

    with op.batch_alter_table('plans', schema=None) as batch_op:
        batch_op.alter_column('code', existing_type=sa.String(length=32), nullable=False)
        batch_op.create_index(batch_op.f('ix_plans_code'), ['code'], unique=True)

    plans_table = sa.table(
        'plans',
        sa.column('id', sa.Uuid()),
        sa.column('code', sa.String(length=32)),
        sa.column('name', sa.String(length=64)),
        sa.column('price_inr', sa.Numeric(precision=10, scale=2)),
        sa.column('price_paise', sa.Integer()),
        sa.column(
            'period',
            sa.Enum('trial', 'monthly', 'yearly', name='planperiod', native_enum=False, length=24),
        ),
        sa.column('billing_period_days', sa.Integer()),
        sa.column('max_devices', sa.Integer()),
        sa.column('max_staff', sa.Integer()),
        sa.column('max_orders_per_month', sa.Integer()),
        sa.column('max_jobs_per_month', sa.Integer()),
        sa.column('features_json', sa.JSON()),
        sa.column('is_active', sa.Boolean()),
    )
    op.bulk_insert(
        plans_table,
        [
            {
                'id': uuid.uuid5(uuid.NAMESPACE_DNS, 'xeroxy.plan.BASIC'),
                'code': 'BASIC',
                'name': 'Basic',
                'price_inr': Decimal('299.00'),
                'price_paise': 29900,
                'period': 'monthly',
                'billing_period_days': 30,
                'max_devices': 1,
                'max_staff': 2,
                'max_orders_per_month': 300,
                'max_jobs_per_month': 300,
                'features_json': {'description': 'Basic plan: 1 device, 300 jobs/month'},
                'is_active': True,
            },
            {
                'id': uuid.uuid5(uuid.NAMESPACE_DNS, 'xeroxy.plan.STANDARD'),
                'code': 'STANDARD',
                'name': 'Standard',
                'price_inr': Decimal('599.00'),
                'price_paise': 59900,
                'period': 'monthly',
                'billing_period_days': 30,
                'max_devices': 2,
                'max_staff': 5,
                'max_orders_per_month': 1500,
                'max_jobs_per_month': 1500,
                'features_json': {'description': 'Standard plan: 2 devices, 1500 jobs/month'},
                'is_active': True,
            },
            {
                'id': uuid.uuid5(uuid.NAMESPACE_DNS, 'xeroxy.plan.PRO'),
                'code': 'PRO',
                'name': 'Pro',
                'price_inr': Decimal('999.00'),
                'price_paise': 99900,
                'period': 'monthly',
                'billing_period_days': 30,
                'max_devices': 5,
                'max_staff': 15,
                'max_orders_per_month': None,
                'max_jobs_per_month': None,
                'features_json': {'description': 'Pro plan: 5 devices, unlimited jobs'},
                'is_active': True,
            },
        ],
    )

    with op.batch_alter_table('subscriptions', schema=None) as batch_op:
        batch_op.add_column(sa.Column('plan_id', sa.Uuid(), nullable=True))
        batch_op.add_column(
            sa.Column('plan_code', sa.String(length=32), server_default='FREE_TRIAL', nullable=False)
        )
        batch_op.add_column(
            sa.Column('cancel_at_period_end', sa.Boolean(), server_default=sa.false(), nullable=False)
        )
        batch_op.create_index(batch_op.f('ix_subscriptions_plan_id'), ['plan_id'], unique=False)
        batch_op.create_foreign_key(
            'fk_subscriptions_plan_id_plans', 'plans', ['plan_id'], ['id'], ondelete='SET NULL'
        )


def downgrade() -> None:
    with op.batch_alter_table('subscriptions', schema=None) as batch_op:
        batch_op.drop_constraint('fk_subscriptions_plan_id_plans', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_subscriptions_plan_id'))
        batch_op.drop_column('cancel_at_period_end')
        batch_op.drop_column('plan_code')
        batch_op.drop_column('plan_id')

    op.execute("DELETE FROM plans WHERE code IN ('BASIC', 'STANDARD', 'PRO')")
    op.execute("UPDATE plans SET is_active = true WHERE name IN ('FREE_TRIAL', 'STARTER', 'MONTHLY', 'YEARLY')")

    with op.batch_alter_table('plans', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_plans_code'))
        batch_op.drop_column('max_jobs_per_month')
        batch_op.drop_column('billing_period_days')
        batch_op.drop_column('price_paise')
        batch_op.drop_column('code')

    with op.batch_alter_table('subscription_payments', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_subscription_payments_status'))
        batch_op.drop_index(batch_op.f('ix_subscription_payments_shop_id'))
        batch_op.drop_index(batch_op.f('ix_subscription_payments_provider_order_id'))
        batch_op.drop_index(batch_op.f('ix_subscription_payments_plan_id'))

    op.drop_table('subscription_payments')
