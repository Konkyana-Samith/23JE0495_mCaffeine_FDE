"""JSON API. Every endpoint except /api/login requires a session (401 otherwise);
all permission and state rules live in services.py."""
from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.services import workflow as services
from app.core.db import get_db
from app.core.errors import AppError
from app.models import PurchaseOrder, User
from app.services.parsing import format_qty, paise_to_plain
from app.core.security import api_user, authenticate
from app.services.storage import StorageError, storage
from app.services.uploads import process_upload, read_pdf_upload, read_upload_token

router = APIRouter(prefix="/api", tags=["api"])

Scalar = str | int | float | None


class LoginIn(BaseModel):
    username: str
    password: str


class ItemIn(BaseModel):
    sku: Scalar = ""
    description: Scalar = ""
    quantity: Scalar = None
    unit_price: Scalar = None
    line_total: Scalar = None


class POIn(BaseModel):
    po_number: Scalar = None
    po_date: Scalar = None
    vendor_name: Scalar = None
    document_total: Scalar = None
    items: list[ItemIn] = Field(default_factory=list)
    upload_token: str | None = None


class RejectIn(BaseModel):
    reason: str | None = None


def user_json(u: User) -> dict:
    return {"id": u.id, "username": u.username, "full_name": u.full_name,
            "roles": sorted(u.role_names)}


def po_json(po: PurchaseOrder, detail: bool = False) -> dict:
    d = {
        "id": po.id, "po_number": po.po_number, "po_date": po.po_date.isoformat(),
        "vendor_name": po.vendor_name, "status": po.status, "created_by": po.created_by,
        "document_total": paise_to_plain(po.document_total_paise),
        "calculated_total": paise_to_plain(po.calculated_total_paise),
        "totals_match": abs(po.document_total_paise - po.calculated_total_paise) <= 100
        if po.items else None,
        "extraction_method": po.extraction_method,
        "has_pdf": bool(po.pdf_storage_key),
        "created_at": po.created_at.isoformat(), "updated_at": po.updated_at.isoformat(),
    }
    if detail:
        d["line_items"] = [{"sku": i.sku, "description": i.description,
                            "quantity": format_qty(i.quantity),
                            "unit_price": paise_to_plain(i.unit_price_paise),
                            "line_total": paise_to_plain(i.line_total_paise)} for i in po.items]
        d["checks"] = [c.__dict__ for c in services.checks_for(po).checks]
        d["history"] = history_json(po)
    return d


def history_json(po: PurchaseOrder) -> list[dict]:
    return [{"id": a.id, "po_id": a.po_id, "actor_id": a.actor_id, "actor": a.actor.username,
             "action": a.action, "from_status": a.from_status, "to_status": a.to_status,
             "remark": a.remark, "timestamp": a.created_at.isoformat()} for a in po.actions]


def _raw(body: POIn) -> dict:
    d = body.model_dump(exclude={"upload_token"})
    return d


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    user = authenticate(db, body.username, body.password)
    if user is None:
        raise AppError(401, "Invalid username or password.")
    request.session.clear()
    request.session["uid"] = user.id
    return user_json(user)


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return {"detail": "Logged out."}


@router.get("/me")
def me(user: User = Depends(api_user)):
    return user_json(user)


@router.get("/pos")
def my_pos(user: User = Depends(api_user), db: Session = Depends(get_db)):
    return [po_json(p) for p in services.list_own(db, user)]


@router.get("/approvals")
def approval_queue(user: User = Depends(api_user), db: Session = Depends(get_db)):
    return [po_json(p) for p in services.list_for_approver(db, user)]


@router.post("/pos/extract")
async def extract(file: UploadFile = File(...), user: User = Depends(api_user)):
    data, name = await read_pdf_upload(file)
    result, token = process_upload(user, data, name)
    return {"readable": result.readable, "extraction_method": result.method,
            "message": result.message, "warnings": result.warnings, "fields": result.fields,
            "line_items": result.items, "upload_token": token}


@router.post("/pos", status_code=201)
def create(body: POIn, user: User = Depends(api_user), db: Session = Depends(get_db)):
    pdf = read_upload_token(body.upload_token, user)
    po = services.create_po(db, user, _raw(body), pdf=pdf,
                            extraction_method=pdf["method"] if pdf else "manual")
    return po_json(po, detail=True)


@router.get("/pos/{po_id}")
def get_one(po_id: int, user: User = Depends(api_user), db: Session = Depends(get_db)):
    return po_json(services.get_po(db, user, po_id), detail=True)


@router.put("/pos/{po_id}")
def edit(po_id: int, body: POIn, user: User = Depends(api_user), db: Session = Depends(get_db)):
    return po_json(services.update_po(db, user, po_id, _raw(body)), detail=True)


@router.post("/pos/{po_id}/submit")
def submit(po_id: int, user: User = Depends(api_user), db: Session = Depends(get_db)):
    return po_json(services.submit_po(db, user, po_id), detail=True)


@router.post("/pos/{po_id}/approve")
def approve(po_id: int, user: User = Depends(api_user), db: Session = Depends(get_db)):
    return po_json(services.decide_po(db, user, po_id, approve=True), detail=True)


@router.post("/pos/{po_id}/reject")
def reject(po_id: int, body: RejectIn | None = None, user: User = Depends(api_user),
           db: Session = Depends(get_db)):
    return po_json(services.decide_po(db, user, po_id, approve=False,
                                      reason=body.reason if body else None), detail=True)


@router.get("/pos/{po_id}/history")
def history(po_id: int, user: User = Depends(api_user), db: Session = Depends(get_db)):
    return history_json(services.get_po(db, user, po_id))


@router.get("/pos/{po_id}/pdf")
def pdf(po_id: int, user: User = Depends(api_user), db: Session = Depends(get_db)):
    po = services.get_po(db, user, po_id)
    if not po.pdf_storage_key:
        raise AppError(404, "This PO has no PDF attached.")
    try:
        return RedirectResponse(storage.signed_url(po.pdf_storage_key), status_code=307)
    except StorageError:
        raise AppError(502, "The PDF could not be retrieved from file storage right now.")
