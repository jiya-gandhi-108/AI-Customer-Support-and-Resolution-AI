import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, DemoFlag, TenantOwned, Timestamps, UUIDPk
from app.models.enums import CustomerStatus, OrderStatus, SubscriptionStatus, db_enum


class Customer(UUIDPk, Timestamps, TenantOwned, DemoFlag, Base):
    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("organization_id", "external_id"),
        Index("ix_customers_org_email", "organization_id", "email"),
        Index("ix_customers_org_last_interaction", "organization_id", "last_interaction_at"),
    )

    external_id: Mapped[str | None] = mapped_column(String(120))  # ID in the business's own system
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str | None] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[CustomerStatus] = mapped_column(
        db_enum(CustomerStatus, "customer_status"), default=CustomerStatus.ACTIVE, nullable=False
    )
    tags: Mapped[list[str]] = mapped_column(ARRAY(String(60)), default=list, server_default="{}", nullable=False)
    preferred_language: Mapped[str | None] = mapped_column(String(10))
    registered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_interaction_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    ai_summary: Mapped[str | None] = mapped_column(Text)
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)

    orders: Mapped[list["Order"]] = relationship(back_populates="customer")


class Product(UUIDPk, Timestamps, TenantOwned, DemoFlag, Base):
    __tablename__ = "products"
    __table_args__ = (UniqueConstraint("organization_id", "sku"),)

    sku: Mapped[str] = mapped_column(String(80), nullable=False)
    name: Mapped[str] = mapped_column(String(250), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(120))
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="USD", server_default="USD", nullable=False)
    return_window_days: Mapped[int] = mapped_column(default=30, server_default="30", nullable=False)
    is_returnable: Mapped[bool] = mapped_column(default=True, server_default="true", nullable=False)


class Order(UUIDPk, Timestamps, TenantOwned, DemoFlag, Base):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("organization_id", "order_number"),
        Index("ix_orders_org_customer", "organization_id", "customer_id"),
        CheckConstraint("total_amount >= 0", name="total_nonneg"),
    )

    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customers.id", ondelete="CASCADE"), nullable=False
    )
    order_number: Mapped[str] = mapped_column(String(60), nullable=False)  # human-facing, e.g. ORD-10482
    status: Mapped[OrderStatus] = mapped_column(db_enum(OrderStatus, "order_status"), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="USD", server_default="USD", nullable=False)
    # [{product_id, sku, name, quantity, unit_price}]
    line_items: Mapped[list[dict]] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    payment_transaction_ids: Mapped[list[str]] = mapped_column(
        ARRAY(String(80)), default=list, server_default="{}", nullable=False
    )
    shipping_address: Mapped[dict | None] = mapped_column(JSONB)
    carrier: Mapped[str | None] = mapped_column(String(80))
    tracking_number: Mapped[str | None] = mapped_column(String(120))
    tracking_events: Mapped[list[dict]] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    placed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    estimated_delivery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    refunded_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0, server_default="0", nullable=False)
    source: Mapped[str] = mapped_column(String(40), default="mock", server_default="mock", nullable=False)

    customer: Mapped[Customer] = relationship(back_populates="orders")


class Subscription(UUIDPk, Timestamps, TenantOwned, DemoFlag, Base):
    __tablename__ = "subscriptions"
    __table_args__ = (
        UniqueConstraint("organization_id", "subscription_number"),
        Index("ix_subscriptions_org_customer", "organization_id", "customer_id"),
    )

    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customers.id", ondelete="CASCADE"), nullable=False
    )
    subscription_number: Mapped[str] = mapped_column(String(60), nullable=False)
    plan_name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[SubscriptionStatus] = mapped_column(
        db_enum(SubscriptionStatus, "subscription_status"), nullable=False
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="USD", server_default="USD", nullable=False)
    billing_interval: Mapped[str] = mapped_column(String(20), default="month", server_default="month")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
