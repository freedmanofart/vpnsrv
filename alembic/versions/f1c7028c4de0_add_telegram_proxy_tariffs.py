"""Подписки Telegram Proxy с отдельной выдачей ключей.

Revision ID: f1c7028c4de0
Revises: a8b2d91c6f04
"""

from alembic import op
import sqlalchemy as sa

revision = "f1c7028c4de0"
down_revision = "a8b2d91c6f04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "plans", sa.Column("product", sa.String(32), nullable=False, server_default="vpn")
    )
    op.create_table(
        "telegram_proxy_subscriptions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("plan_id", sa.Integer, sa.ForeignKey("plans.id"), nullable=False),
        sa.Column("node_id", sa.Integer, sa.ForeignKey("vpn_nodes.id"), nullable=False),
        sa.Column("inbound_id", sa.Integer, nullable=False),
        sa.Column("panel_email", sa.String(128), nullable=False, unique=True),
        sa.Column("secret", sa.String(512), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_telegram_proxy_subscriptions_user_id", "telegram_proxy_subscriptions", ["user_id"])
    op.add_column("payments", sa.Column("telegram_proxy_subscription_id", sa.Integer, nullable=True))
    op.create_foreign_key(
        "fk_payments_telegram_proxy_subscription",
        "payments",
        "telegram_proxy_subscriptions",
        ["telegram_proxy_subscription_id"],
        ["id"],
    )
    op.create_index(
        "ix_payments_telegram_proxy_subscription_id", "payments", ["telegram_proxy_subscription_id"]
    )
    # Enable checkout after the matching API and MTProto inbound are ready.
    op.execute(
        """
        INSERT INTO plan_packages (code, name, description, max_connections, traffic_limit_gb, sort_order, is_active)
        VALUES ('telegram-proxy', 'Telegram Proxy', 'Персональный ключ для Telegram · безлимитный трафик',
                1, 0, 40, false)
        """
    )
    for months, days, price in ((1, 30, 99), (3, 90, 250), (6, 180, 499)):
        op.execute(
            sa.text(
                """
                INSERT INTO plans (package_id, code, name, duration_days, max_connections, traffic_limit_gb,
                                   price, currency, is_active, is_public, product)
                SELECT id, :code, :name, :days, 1, 0, :price, 'RUB', false, false, 'telegram_proxy'
                FROM plan_packages WHERE code = 'telegram-proxy'
                """
            ).bindparams(code=f"telegram-proxy_{months}m", name=f"{months} мес.", days=days, price=price)
        )


def downgrade() -> None:
    op.execute("DELETE FROM plans WHERE product = 'telegram_proxy'")
    op.execute("DELETE FROM plan_packages WHERE code = 'telegram-proxy'")
    op.drop_index("ix_payments_telegram_proxy_subscription_id", table_name="payments")
    op.drop_constraint("fk_payments_telegram_proxy_subscription", "payments", type_="foreignkey")
    op.drop_column("payments", "telegram_proxy_subscription_id")
    op.drop_index("ix_telegram_proxy_subscriptions_user_id", table_name="telegram_proxy_subscriptions")
    op.drop_table("telegram_proxy_subscriptions")
    op.drop_column("plans", "product")
