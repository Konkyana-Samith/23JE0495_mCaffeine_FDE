"""Relational schema.

Money is stored as integer paise (BIGINT). Quantities are exact NUMERIC.
Timestamps are TIMESTAMPTZ set by the database server (stored in UTC).
"""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger, CheckConstraint, Date, DateTime, ForeignKey, Integer, Numeric,
    String, Text, UniqueConstraint, func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base

ROLE_CREATOR = "CREATOR"
ROLE_APPROVER = "APPROVER"

DRAFT, SUBMITTED, APPROVED, REJECTED = "DRAFT", "SUBMITTED", "APPROVED", "REJECTED"
STATUSES = (DRAFT, SUBMITTED, APPROVED, REJECTED)

# Action history vocabulary. SUBMIT/APPROVE/REJECT/RESUBMIT are the workflow
# actions the brief requires; CREATE/EDIT are extra context for auditors.
A_CREATE, A_EDIT, A_SUBMIT, A_APPROVE, A_REJECT, A_RESUBMIT = (
    "CREATE", "EDIT", "SUBMIT", "APPROVE", "REJECT", "RESUBMIT")
ACTIONS = (A_CREATE, A_EDIT, A_SUBMIT, A_APPROVE, A_REJECT, A_RESUBMIT)


def _in(values):
    return "(" + ",".join(f"'{v}'" for v in values) + ")"


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(128), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)

    roles: Mapped[list["UserRole"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", lazy="selectin")

    @property
    def role_names(self) -> set[str]:
        return {r.role for r in self.roles}

    @property
    def is_creator(self) -> bool:
        return ROLE_CREATOR in self.role_names

    @property
    def is_approver(self) -> bool:
        return ROLE_APPROVER in self.role_names


class UserRole(Base):
    __tablename__ = "user_roles"
    __table_args__ = (
        CheckConstraint(f"role IN {_in((ROLE_CREATOR, ROLE_APPROVER))}", name="ck_user_roles_role"),
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    role: Mapped[str] = mapped_column(String(16), primary_key=True)
    user: Mapped[User] = relationship(back_populates="roles")


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (
        # The duplicate-PO guarantee lives in the database itself, across all
        # creators and statuses.
        UniqueConstraint("po_number", name="uq_purchase_orders_po_number"),
        CheckConstraint(f"status IN {_in(STATUSES)}", name="ck_purchase_orders_status"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    po_number: Mapped[str] = mapped_column(String(64), nullable=False)
    po_date: Mapped[date] = mapped_column(Date, nullable=False)
    vendor_name: Mapped[str] = mapped_column(String(200), nullable=False)
    document_total_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    calculated_total_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=DRAFT)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    pdf_storage_key: Mapped[str | None] = mapped_column(String(300))
    pdf_filename: Mapped[str | None] = mapped_column(String(300))
    extraction_method: Mapped[str] = mapped_column(String(40), nullable=False, default="manual")
    extraction_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)

    creator: Mapped[User] = relationship(lazy="joined")
    items: Mapped[list["LineItem"]] = relationship(
        back_populates="po", cascade="all, delete-orphan",
        order_by="LineItem.line_no", lazy="selectin")
    actions: Mapped[list["POAction"]] = relationship(
        back_populates="po", order_by="POAction.id", lazy="selectin", viewonly=True)


class LineItem(Base):
    __tablename__ = "po_line_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    po_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id", ondelete="CASCADE"),
                                       nullable=False, index=True)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    sku: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    unit_price_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_total_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    po: Mapped[PurchaseOrder] = relationship(back_populates="items")


class POAction(Base):
    """Append-only history. The application never updates or deletes rows, and
    a Postgres trigger (see init_db.py) rejects UPDATE/DELETE as a backstop."""
    __tablename__ = "po_actions"
    __table_args__ = (
        CheckConstraint(f"action IN {_in(ACTIONS)}", name="ck_po_actions_action"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    po_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), nullable=False, index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(16))
    to_status: Mapped[str | None] = mapped_column(String(16))
    remark: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)

    po: Mapped[PurchaseOrder] = relationship(back_populates="actions")
    actor: Mapped[User] = relationship(lazy="joined")
