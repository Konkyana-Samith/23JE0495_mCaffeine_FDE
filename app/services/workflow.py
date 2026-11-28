"""Business rules: every permission and state transition is enforced here,
for both the HTML pages and the JSON API. The UI only hides buttons as a
convenience; nothing relies on it.

Access policy for reading a PO (the single place it is decided: `_visible`):
  * its creator can always see it;
  * a user with the APPROVER role can see any PO that is not a DRAFT;
  * everyone else gets 404 Not Found (we do not reveal that the PO exists).
"""
import logging

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import (
    A_APPROVE, A_CREATE, A_EDIT, A_REJECT, A_RESUBMIT, A_SUBMIT, APPROVED, DRAFT,
    REJECTED, SUBMITTED, LineItem, POAction, PurchaseOrder, User,
)
from app.services.parsing import paise_to_plain
from app.services.validation import CleanPO, ValidationResult, validate_po

log = logging.getLogger("app.workflow")

DUPLICATE_MSG = "A purchase order with this PO number already exists."
EDITABLE = (DRAFT, REJECTED)


def _visible(po: PurchaseOrder, user: User) -> bool:
    return po.created_by == user.id or (user.is_approver and po.status != DRAFT)


def get_po(db: Session, user: User, po_id: int, for_update: bool = False) -> PurchaseOrder:
    q = select(PurchaseOrder).where(PurchaseOrder.id == po_id)
    if for_update:
        q = q.with_for_update(of=PurchaseOrder)
    po = db.execute(q).unique().scalar_one_or_none()
    if po is None or not _visible(po, user):
        if po is not None:
            log.warning("ACCESS DENIED user=%s po_id=%s (not owner, not visible) -> 404",
                        user.username, po_id)
        raise AppError(404, "Purchase order not found.")
    return po


def list_own(db: Session, user: User) -> list[PurchaseOrder]:
    return list(db.execute(select(PurchaseOrder).where(PurchaseOrder.created_by == user.id)
                           .order_by(PurchaseOrder.updated_at.desc())).unique().scalars())


def list_for_approver(db: Session, user: User, status: str = SUBMITTED) -> list[PurchaseOrder]:
    if not user.is_approver:
        raise AppError(403, "Only approvers can view the approval queue.")
    return list(db.execute(select(PurchaseOrder).where(PurchaseOrder.status == status)
                           .order_by(PurchaseOrder.updated_at.asc())).unique().scalars())


def _record(db: Session, po: PurchaseOrder, user: User, action: str, frm, to, remark=None):
    db.add(POAction(po_id=po.id, actor_id=user.id, action=action,
                    from_status=frm, to_status=to, remark=remark))


def _apply(po: PurchaseOrder, clean: CleanPO) -> None:
    po.po_number = clean.po_number
    po.po_date = clean.po_date
    po.vendor_name = clean.vendor_name
    po.document_total_paise = clean.document_total_paise
    po.calculated_total_paise = clean.calculated_total_paise
    po.items = [LineItem(line_no=n + 1, sku=i.sku, description=i.description,
                         quantity=i.quantity, unit_price_paise=i.unit_price_paise,
                         line_total_paise=i.line_total_paise)
                for n, i in enumerate(clean.items)]


def _number_taken(db: Session, po_number: str, exclude_id: int | None = None) -> bool:
    q = select(func.count()).select_from(PurchaseOrder).where(PurchaseOrder.po_number == po_number)
    if exclude_id:
        q = q.where(PurchaseOrder.id != exclude_id)
    return db.execute(q).scalar_one() > 0


def _raise_invalid(v: ValidationResult, verb: str):
    raise AppError(422, f"Please fix the highlighted fields before {verb}.",
                   field_errors=v.field_flags(), checks=v.checks)


def _commit_or_duplicate(db: Session):
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        if "uq_purchase_orders_po_number" in str(e.orig):
            # Database unique constraint is the real guarantee (covers races).
            raise AppError(409, DUPLICATE_MSG, field_errors={"po_number": DUPLICATE_MSG})
        raise


def create_po(db: Session, user: User, raw: dict, pdf: dict | None = None,
              extraction_method: str = "manual", extraction_note: str | None = None) -> PurchaseOrder:
    if not user.is_creator:
        raise AppError(403, "Only users with the Creator role can create purchase orders.")
    v = validate_po(raw)
    if not v.ok_to_save:
        _raise_invalid(v, "saving")
    if _number_taken(db, v.clean.po_number):
        raise AppError(409, DUPLICATE_MSG, field_errors={"po_number": DUPLICATE_MSG})
    po = PurchaseOrder(status=DRAFT, created_by=user.id, extraction_method=extraction_method,
                       extraction_note=extraction_note)
    if pdf:
        po.pdf_storage_key, po.pdf_filename = pdf["key"], pdf["filename"]
    _apply(po, v.clean)
    db.add(po)
    try:
        db.flush()  # INSERT happens here; the unique constraint fires on a race
    except IntegrityError as e:
        db.rollback()
        if "uq_purchase_orders_po_number" in str(e.orig):
            raise AppError(409, DUPLICATE_MSG, field_errors={"po_number": DUPLICATE_MSG})
        raise
    _record(db, po, user, A_CREATE, None, DRAFT)
    _commit_or_duplicate(db)
    log.info("PO created id=%s number=%s by=%s method=%s", po.id, po.po_number, user.username,
             extraction_method)
    return po


def _require_owner_editable(po: PurchaseOrder, user: User, verb: str):
    if po.created_by != user.id:
        # Only reachable by an approver viewing someone else's PO.
        log.warning("DENIED %s by non-owner user=%s po=%s", verb, user.username, po.id)
        raise AppError(403, f"Only the creator of this PO can {verb} it. Approvers cannot change PO contents.")
    if not user.is_creator:
        raise AppError(403, f"Only users with the Creator role can {verb} purchase orders.")
    if po.status not in EDITABLE:
        raise AppError(409, f"This PO is {po.status} and is locked; it can no longer be changed.")


def update_po(db: Session, user: User, po_id: int, raw: dict) -> PurchaseOrder:
    po = get_po(db, user, po_id, for_update=True)
    _require_owner_editable(po, user, "edit")
    v = validate_po(raw)
    if not v.ok_to_save:
        db.rollback()
        _raise_invalid(v, "saving")
    if _number_taken(db, v.clean.po_number, exclude_id=po.id):
        db.rollback()
        raise AppError(409, DUPLICATE_MSG, field_errors={"po_number": DUPLICATE_MSG})
    _apply(po, v.clean)
    po.updated_at = func.now()
    _record(db, po, user, A_EDIT, po.status, po.status)
    _commit_or_duplicate(db)
    log.info("PO edited id=%s by=%s", po.id, user.username)
    db.refresh(po)
    return po


def stored_as_raw(po: PurchaseOrder) -> dict:
    """Re-express a stored PO as raw input so submit re-runs the same checks."""
    return {
        "po_number": po.po_number, "po_date": po.po_date.isoformat(),
        "vendor_name": po.vendor_name, "document_total": paise_to_plain(po.document_total_paise),
        "items": [{"sku": i.sku, "description": i.description, "quantity": str(i.quantity),
                   "unit_price": paise_to_plain(i.unit_price_paise),
                   "line_total": paise_to_plain(i.line_total_paise)}
                  for i in po.items],
    }


def checks_for(po: PurchaseOrder) -> ValidationResult:
    return validate_po(stored_as_raw(po))


def submit_po(db: Session, user: User, po_id: int) -> PurchaseOrder:
    po = get_po(db, user, po_id, for_update=True)
    _require_owner_editable(po, user, "submit")
    v = checks_for(po)  # all checks run again, whatever the browser sent
    if not v.ok_to_submit:
        db.rollback()
        raise AppError(422, "This PO cannot be submitted until the failed checks are fixed: " +
                       " ".join(c.message for c in v.failed_checks) +
                       " ".join(v.errors.values()), field_errors=v.field_flags(), checks=v.checks)
    frm = po.status
    action = A_RESUBMIT if frm == REJECTED else A_SUBMIT
    res = db.execute(update(PurchaseOrder)
                     .where(PurchaseOrder.id == po.id, PurchaseOrder.status == frm,
                            PurchaseOrder.created_by == user.id)
                     .values(status=SUBMITTED, updated_at=func.now()))
    if res.rowcount != 1:
        db.rollback()
        raise AppError(409, "This PO changed while you were working on it. Reload and try again.")
    _record(db, po, user, action, frm, SUBMITTED)
    db.commit()
    log.info("PO %s id=%s by=%s", action, po.id, user.username)
    db.refresh(po)
    return po


def decide_po(db: Session, user: User, po_id: int, approve: bool, reason: str | None = None) -> PurchaseOrder:
    verb = "approve" if approve else "reject"
    if not user.is_approver:
        log.warning("DENIED %s po=%s by non-approver user=%s -> 403", verb, po_id, user.username)
        raise AppError(403, "Only approvers can approve or reject purchase orders.")
    reason = (reason or "").strip()
    if not approve and not reason:
        raise AppError(400, "A reason is required to reject a purchase order.",
                       field_errors={"reason": "Please give a reason for the rejection."})
    po = get_po(db, user, po_id)
    if po.created_by == user.id:
        log.warning("DENIED %s of own PO po=%s user=%s -> 403", verb, po_id, user.username)
        raise AppError(403, "You cannot approve or reject a purchase order you created.")
    if po.status != SUBMITTED:
        raise AppError(409, f"Only SUBMITTED purchase orders can be {verb}d; this one is {po.status}.")
    to = APPROVED if approve else REJECTED
    # Atomic conditional update: of two concurrent decisions, exactly one matches.
    res = db.execute(update(PurchaseOrder)
                     .where(PurchaseOrder.id == po.id, PurchaseOrder.status == SUBMITTED,
                            PurchaseOrder.created_by != user.id)
                     .values(status=to, updated_at=func.now()))
    if res.rowcount != 1:
        db.rollback()
        log.warning("CONFLICT %s po=%s user=%s: status changed concurrently", verb, po_id, user.username)
        raise AppError(409, "This PO has already been decided by someone else.")
    _record(db, po, user, A_APPROVE if approve else A_REJECT, SUBMITTED, to, reason or None)
    db.commit()
    log.info("PO %sD id=%s by=%s", verb.upper(), po.id, user.username)
    db.refresh(po)
    return po
