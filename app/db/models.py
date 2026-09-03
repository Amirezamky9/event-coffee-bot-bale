"""SQLAlchemy 2 typed ORM models for the Bale Coffee Shop.

Status/churn-sensitive note: order status is a plain string column. Allowed
values and their transitions are enforced in service layers, not at the DB layer,
so the mapping stays authoritative in one place.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from app.db.engine import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("idx_users_phone", "phone"),
        Index("idx_users_username", "username"),
    )

    # ``tg_id`` is the stable application name; the live DB column is platform_user_id.
    tg_id: Mapped[int] = mapped_column("platform_user_id", BigInteger, primary_key=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)

    def __init__(self, **kwargs: Any) -> None:
        # Keep the old public model name working while the database column stays tg_id.
        if "platform_user_id" in kwargs:
            if "tg_id" in kwargs:
                raise TypeError("pass only one of tg_id or platform_user_id")
            kwargs["tg_id"] = kwargs.pop("platform_user_id")
        super().__init__(**kwargs)

    @property
    def platform_user_id(self) -> int:
        return self.tg_id

    @platform_user_id.setter
    def platform_user_id(self, value: int) -> None:
        self.tg_id = value

    display_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    first_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    postal_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    rejection_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_blocked: Mapped[bool] = mapped_column(nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    cart_items: Mapped[list[CartItem]] = relationship(
        "CartItem",
        back_populates="user",
        cascade="all, delete-orphan",
        primaryjoin="User.tg_id == foreign(CartItem.user_id)",
    )
    orders: Mapped[list[Order]] = relationship(
        "Order",
        back_populates="user",
        cascade="all, delete-orphan",
        primaryjoin="User.tg_id == foreign(Order.user_id)",
    )


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("stock_grams >= 0", name="ck_products_stock_nonnegative"),
        CheckConstraint("admin_held_grams >= 0", name="ck_products_admin_held_nonnegative"),
        CheckConstraint("order_reserved_grams >= 0", name="ck_products_order_reserved_nonnegative"),
        CheckConstraint("sold_grams >= 0", name="ck_products_sold_nonnegative"),
        CheckConstraint(
            "admin_held_grams + sold_grams + order_reserved_grams <= stock_grams",
            name="ck_products_allocation_le_stock",
        ),
        CheckConstraint("base_price_per_kg > 0", name="ck_products_price_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Pricing (base_price_per_kg in Rial per 1000g; price is legacy snapshot)
    base_price_per_kg: Mapped[int] = mapped_column(Integer, nullable=False, default=1_000_000)
    price: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    weight_variants: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    package_markups: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    is_canonical: Mapped[bool] = mapped_column(nullable=False, default=True)

    # 4-Component Inventory Ledger (in integer grams)
    stock_grams: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    admin_held_grams: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    order_reserved_grams: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sold_grams: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    grind_option: Mapped[bool] = mapped_column(nullable=False, default=False)
    image_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    active: Mapped[bool] = mapped_column(nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    cart_items: Mapped[list[CartItem]] = relationship(
        "CartItem",
        back_populates="product",
        cascade="all, delete-orphan",
    )

    def get_markup(self, weight_grams: int) -> int:
        """Return non-negative integer percentage markup for package weight."""
        raw_markups: Any = self.package_markups
        if not raw_markups or not isinstance(raw_markups, dict):
            return 0
        val = raw_markups.get(str(weight_grams), raw_markups.get(weight_grams, 0))
        if val is None:
            return 0
        try:
            return max(0, int(val))
        except (ValueError, TypeError):
            return 0

    @property
    def canonical_weights(self) -> list[int]:
        """Return package weight variants as a sorted list of integer grams."""
        raw = self.weight_variants or []
        res: list[int] = []
        for item in raw:
            try:
                if isinstance(item, int):
                    res.append(item)
                elif isinstance(item, str) and item.strip().isdigit():
                    res.append(int(item.strip()))
            except Exception:
                continue
        return sorted(res)

    @property
    def available_grams(self) -> int:
        """Free capacity available for customer checkout orders."""
        return (
            self.stock_grams - self.admin_held_grams - self.sold_grams - self.order_reserved_grams
        )

    @property
    def physical_on_hand_grams(self) -> int:
        """Actual physical stock present in warehouse."""
        return self.stock_grams - self.sold_grams


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (
        Index("uq_cart_choice", "user_id", "product_id", "weight", "grind", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=False
    )
    weight: Mapped[str | None] = mapped_column(String(16), nullable=True)
    weight_grams: Mapped[int] = mapped_column(Integer, nullable=False, default=250)
    grind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    qty: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    user: Mapped[User] = relationship(
        "User",
        back_populates="cart_items",
        primaryjoin="foreign(CartItem.user_id) == User.tg_id",
    )
    product: Mapped[Product] = relationship(
        "Product",
        back_populates="cart_items",
    )


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        Index("idx_orders_user_created", "user_id", text("id DESC")),
        Index("idx_orders_status_id", "status", text("id DESC")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="new")
    total: Mapped[int] = mapped_column(Integer, nullable=False)  # Rial
    allocated_grams: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Free-text delivery note set by the admin alongside a status change
    # (e.g. «تحویل اداره پست شد، کد رهگیری: 123456»), shown in the customer's
    # order-tracking detail.
    tracking_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Snapshot of the shipping/customer fields at checkout time. Kept on the
    # order so admins see delivery info even if the profile later changes.
    shipping: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False, default=dict)
    payment_method: Mapped[str] = mapped_column(String(24), nullable=False, default="c2c")
    bale_transaction_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    bale_invoice_payload: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    user: Mapped[User] = relationship(
        "User",
        back_populates="orders",
        primaryjoin="foreign(Order.user_id) == User.tg_id",
    )
    payment_transactions: Mapped[list[BalePaymentTransaction]] = relationship(
        "BalePaymentTransaction",
        back_populates="order",
        cascade="all, delete-orphan",
    )
    items: Mapped[list[OrderItem]] = relationship(
        "OrderItem",
        back_populates="order",
        cascade="all, delete-orphan",
    )
    events: Mapped[list[OrderEvent]] = relationship(
        "OrderEvent",
        back_populates="order",
        cascade="all, delete-orphan",
    )
    receipts: Mapped[list[PaymentReceipt]] = relationship(
        "PaymentReceipt",
        back_populates="order",
        cascade="all, delete-orphan",
    )
    admin_deliveries: Mapped[list[AdminReceiptDelivery]] = relationship(
        "AdminReceiptDelivery",
        back_populates="order",
        cascade="all, delete-orphan",
    )


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (Index("idx_order_items_order_id", "order_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    product_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    price: Mapped[int] = mapped_column(Integer, nullable=False)  # legacy snapshot Rial
    unit_price: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )  # package unit price snapshot
    markup_percent: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )  # package retail markup percentage snapshot
    weight: Mapped[str | None] = mapped_column(String(16), nullable=True)
    weight_grams: Mapped[int] = mapped_column(Integer, nullable=False, default=250)
    allocated_grams: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    grind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    qty: Mapped[int] = mapped_column(Integer, nullable=False)

    order: Mapped[Order] = relationship("Order", back_populates="items")


class OrderEvent(Base):
    __tablename__ = "order_events"
    __table_args__ = (Index("idx_order_events_order_id", "order_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(16), nullable=False, default="customer")
    actor_id: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    delta_grams: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    order: Mapped[Order] = relationship("Order", back_populates="events")


class PaymentReceipt(Base):
    __tablename__ = "payment_receipts"
    __table_args__ = (Index("idx_payment_receipts_order_id", "order_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # NOT unique — a customer may re-submit a receipt after a rejection, and
    # each upload is its own row (audit history + the 2-attempt limit are
    # derived from the row count).
    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_id: Mapped[str] = mapped_column(Text, nullable=False)
    unique_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    order: Mapped[Order] = relationship("Order", back_populates="receipts")

    admin_deliveries: Mapped[list[AdminReceiptDelivery]] = relationship(
        "AdminReceiptDelivery",
        back_populates="receipt",
        cascade="all, delete-orphan",
    )


class AdminReceiptDelivery(Base):
    """Additive tracking of receipt notification messages sent to admin chats.

    Allows the bot to edit or disable every delivered message when any admin
    makes a final decision (approve/reject).
    """

    __tablename__ = "admin_receipt_deliveries"
    __table_args__ = (
        Index("idx_admin_receipt_deliveries_order_id", "order_id"),
        Index("idx_admin_receipt_deliveries_receipt_id", "receipt_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_id: Mapped[int | None] = mapped_column(
        ForeignKey("payment_receipts.id", ondelete="CASCADE"), nullable=True, index=True
    )
    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    admin_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sync_status: Mapped[str | None] = mapped_column(String(24), nullable=True, default=None)
    final_actor_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    final_status: Mapped[str | None] = mapped_column(String(24), nullable=True)

    order: Mapped[Order] = relationship("Order", back_populates="admin_deliveries")

    receipt: Mapped[PaymentReceipt | None] = relationship(
        "PaymentReceipt", back_populates="admin_deliveries"
    )


class AdminAuditEvent(Base):
    """Additive tracking of administrative actions for auditing and compliance."""

    __tablename__ = "admin_audit_events"
    __table_args__ = (
        Index("idx_admin_audit_events_admin_id", "admin_id"),
        Index("idx_admin_audit_events_action", "action"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    admin_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class BalePaymentTransaction(Base):
    __tablename__ = "bale_payment_transactions"
    __table_args__ = (
        Index("idx_bale_pay_trans_id", "transaction_id", unique=True),
        Index("idx_bale_pay_order_id", "order_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    transaction_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    amount: Mapped[int] = mapped_column(Integer, nullable=False)  # Rial
    currency: Mapped[str] = mapped_column(String(16), nullable=False, default="IRR")
    inquiry_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    inquiry_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    order: Mapped[Order] = relationship(
        "Order",
        back_populates="payment_transactions",
    )
