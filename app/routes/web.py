"""Server-rendered HTML pages. They call the same services as the API, so the
rules are identical; unauthenticated visitors are redirected to /login."""
import logging
from itertools import zip_longest

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.services import workflow as services
from app.core.db import get_db
from app.core.errors import AppError
from app.services.extraction import METHOD_MANUAL
from app.models import APPROVED, REJECTED, PurchaseOrder, User
from app.services.parsing import format_date, format_qty, paise_to_plain
from app.core.security import authenticate, web_user
from app.services.storage import StorageError, storage
from app.core.templating import templates
from app.services.uploads import process_upload, read_pdf_upload, read_upload_token

router = APIRouter(include_in_schema=False)
log = logging.getLogger("app.web")


def render(request: Request, name: str, ctx: dict, status: int = 200):
    ctx.setdefault("flash", request.session.pop("flash", None))
    return templates.TemplateResponse(request, name, ctx, status_code=status)


def flash(request: Request, kind: str, msg: str):
    request.session["flash"] = {"kind": kind, "msg": msg}


def go(url: str):
    return RedirectResponse(url, status_code=303)


def home_for(user: User) -> str:
    return "/pos" if user.is_creator else "/approvals"


# ---------------------------------------------------------------- auth pages
@router.get("/")
def index(request: Request, db: Session = Depends(get_db)):
    uid = request.session.get("uid")
    user = db.get(User, uid) if isinstance(uid, int) else None
    return go(home_for(user) if user else "/login")


@router.get("/login")
def login_page(request: Request, next: str = "/"):
    return render(request, "login.html", {"user": None, "next": next, "error": None})


@router.post("/login")
def login_submit(request: Request, username: str = Form(""), password: str = Form(""),
                 next: str = Form("/"), db: Session = Depends(get_db)):
    user = authenticate(db, username, password)
    if user is None:
        log.info("Failed login for username=%r", username[:64])
        return render(request, "login.html", {"user": None, "next": next, "username": username,
                                              "error": "Invalid username or password."}, 401)
    request.session.clear()
    request.session["uid"] = user.id
    log.info("Login user=%s", user.username)
    safe_next = next if next.startswith("/") and not next.startswith("//") and next != "/" else None
    return go(safe_next or home_for(user))


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return go("/login")


# ---------------------------------------------------------------- dashboards
@router.get("/pos")
def my_pos(request: Request, user: User = Depends(web_user), db: Session = Depends(get_db)):
    if not user.is_creator:
        return go("/approvals")
    return render(request, "my_pos.html", {"user": user, "pos": services.list_own(db, user)})


@router.get("/approvals")
def approvals(request: Request, user: User = Depends(web_user), db: Session = Depends(get_db)):
    pending = services.list_for_approver(db, user)  # 403 for non-approvers
    recent = list(db.execute(select(PurchaseOrder)
                             .where(PurchaseOrder.status.in_([APPROVED, REJECTED]))
                             .order_by(PurchaseOrder.updated_at.desc()).limit(15)).unique().scalars())
    return render(request, "approvals.html", {"user": user, "pending": pending, "recent": recent})


# ---------------------------------------------------------------- create / edit
def form_from_request(form) -> tuple[dict, list[dict]]:
    values = {k: (form.get(k) or "").strip() for k in
              ("po_number", "po_date", "vendor_name", "document_total")}
    cols = [form.getlist(k) for k in ("sku", "description", "quantity", "unit_price", "line_total")]
    items = [dict(zip(("sku", "description", "quantity", "unit_price", "line_total"),
                      [(v or "").strip() for v in row]))
             for row in zip_longest(*cols, fillvalue="")]
    items = [i for i in items if any(i.values())]
    return values, items


def form_from_po(po: PurchaseOrder) -> tuple[dict, list[dict]]:
    return ({"po_number": po.po_number, "po_date": format_date(po.po_date),
             "vendor_name": po.vendor_name, "document_total": paise_to_plain(po.document_total_paise)},
            [{"sku": i.sku, "description": i.description, "quantity": format_qty(i.quantity),
              "unit_price": paise_to_plain(i.unit_price_paise),
              "line_total": paise_to_plain(i.line_total_paise)} for i in po.items])


def form_ctx(user, values, items, **kw) -> dict:
    from app.services.validation import validate_po
    ctx = {"user": user, "values": values, "items": items, "flags": {}, "error": None,
           "po": None, "upload_token": "", "extraction": None, "pdf_name": None,
           "checks": [], "method": METHOD_MANUAL}
    ctx.update(kw)
    if values.get("po_number") or items:
        v = validate_po({**values, "items": items})  # live preview of the checks
        ctx["checks"] = v.checks
        merged = v.field_flags()
        merged.update(ctx["flags"])
        ctx["flags"] = merged
    return ctx


@router.get("/pos/new")
def new_po(request: Request, user: User = Depends(web_user)):
    if not user.is_creator:
        raise AppError(403, "Only users with the Creator role can create purchase orders.")
    return render(request, "po_form.html", form_ctx(user, {}, []))


@router.post("/pos/upload")
async def upload_po(request: Request, pdf: UploadFile | None = File(None), user: User = Depends(web_user),
                    db: Session = Depends(get_db)):
    try:
        data, name = await read_pdf_upload(pdf)
        result, token = process_upload(user, data, name)
    except AppError as e:
        return render(request, "po_form.html",
                      form_ctx(user, {}, [], error=e.message, flags=e.field_errors), e.status)
    values = {k: result.fields.get(k, "") for k in ("po_number", "po_date", "vendor_name", "document_total")}
    flags = {}
    if values["po_number"] and services._number_taken(db, values["po_number"].upper()):
        flags["po_number"] = services.DUPLICATE_MSG
    return render(request, "po_form.html", form_ctx(
        user, values, result.items, extraction=result, upload_token=token, pdf_name=name,
        method=result.method, flags=flags))


@router.post("/pos/new")
async def create_po(request: Request, user: User = Depends(web_user), db: Session = Depends(get_db)):
    form = await request.form()
    values, items = form_from_request(form)
    token = form.get("upload_token") or ""
    try:
        pdf = read_upload_token(token, user)
        po = services.create_po(db, user, {**values, "items": items}, pdf=pdf,
                                extraction_method=pdf["method"] if pdf else METHOD_MANUAL)
    except AppError as e:
        return render(request, "po_form.html", form_ctx(
            user, values, items, error=e.message, flags=e.field_errors, upload_token=token,
            pdf_name=form.get("pdf_name"), method=form.get("method") or METHOD_MANUAL), e.status)
    if form.get("intent") == "submit":
        return _submit_and_redirect(request, db, user, po.id)
    flash(request, "ok", f"PO {po.po_number} saved as DRAFT.")
    return go(f"/pos/{po.id}")


@router.get("/pos/{po_id}/edit")
def edit_po(po_id: int, request: Request, user: User = Depends(web_user), db: Session = Depends(get_db)):
    po = services.get_po(db, user, po_id)
    services._require_owner_editable(po, user, "edit")
    values, items = form_from_po(po)
    return render(request, "po_form.html", form_ctx(user, values, items, po=po, method=po.extraction_method))


@router.post("/pos/{po_id}/edit")
async def edit_po_submit(po_id: int, request: Request, user: User = Depends(web_user),
                         db: Session = Depends(get_db)):
    form = await request.form()
    values, items = form_from_request(form)
    try:
        po = services.update_po(db, user, po_id, {**values, "items": items})
    except AppError as e:
        if e.status in (403, 404):
            raise
        po = services.get_po(db, user, po_id)
        return render(request, "po_form.html", form_ctx(
            user, values, items, po=po, error=e.message, flags=e.field_errors,
            method=po.extraction_method), e.status)
    if form.get("intent") == "submit":
        return _submit_and_redirect(request, db, user, po.id)
    flash(request, "ok", "Changes saved.")
    return go(f"/pos/{po.id}")


# ---------------------------------------------------------------- detail + actions
@router.get("/pos/{po_id}")
def po_detail(po_id: int, request: Request, user: User = Depends(web_user), db: Session = Depends(get_db)):
    po = services.get_po(db, user, po_id)
    v = services.checks_for(po)
    return render(request, "po_detail.html", {"user": user, "po": po, "checks": v.checks,
                                              "can_submit": v.ok_to_submit})


def _submit_and_redirect(request, db, user, po_id):
    try:
        po = services.submit_po(db, user, po_id)
        flash(request, "ok", f"PO {po.po_number} submitted for approval.")
    except AppError as e:
        if e.status in (403, 404):
            raise
        flash(request, "error", e.message)
    return go(f"/pos/{po_id}")


@router.post("/pos/{po_id}/submit")
def submit(po_id: int, request: Request, user: User = Depends(web_user), db: Session = Depends(get_db)):
    return _submit_and_redirect(request, db, user, po_id)


@router.post("/pos/{po_id}/approve")
def approve(po_id: int, request: Request, user: User = Depends(web_user), db: Session = Depends(get_db)):
    try:
        po = services.decide_po(db, user, po_id, approve=True)
        flash(request, "ok", f"PO {po.po_number} approved.")
    except AppError as e:
        if e.status in (403, 404):
            raise
        flash(request, "error", e.message)
    return go(f"/pos/{po_id}")


@router.post("/pos/{po_id}/reject")
def reject(po_id: int, request: Request, reason: str = Form(""), user: User = Depends(web_user),
           db: Session = Depends(get_db)):
    try:
        po = services.decide_po(db, user, po_id, approve=False, reason=reason)
        flash(request, "ok", f"PO {po.po_number} rejected.")
    except AppError as e:
        if e.status in (403, 404):
            raise
        flash(request, "error", e.message)
    return go(f"/pos/{po_id}")


@router.get("/pos/{po_id}/pdf")
def open_pdf(po_id: int, user: User = Depends(web_user), db: Session = Depends(get_db)):
    po = services.get_po(db, user, po_id)
    if not po.pdf_storage_key:
        raise AppError(404, "This PO has no PDF attached.")
    try:
        return RedirectResponse(storage.signed_url(po.pdf_storage_key), status_code=303)
    except StorageError:
        raise AppError(502, "The PDF could not be retrieved from file storage right now. Please try again.")
