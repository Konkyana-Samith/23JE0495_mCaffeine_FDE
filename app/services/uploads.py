"""PDF upload handling shared by the HTML pages and the API.

Flow: validate size/type -> read text layer -> store original in object
storage -> return the extraction plus a signed, user-bound "upload token".
The token is what the review form posts back on save, so a user cannot attach
somebody else's stored file by editing a hidden field.
"""
import logging

from fastapi import UploadFile
from itsdangerous import BadSignature, URLSafeTimedSerializer

from app.core.config import settings
from app.core.errors import AppError
from app.services.extraction import ExtractionResult, InvalidPDF, extract_pdf
from app.models import User
from app.services.storage import StorageError, new_key, storage

log = logging.getLogger("app.upload")
_signer = URLSafeTimedSerializer(settings.session_secret, salt="pdf-upload-v1")
TOKEN_MAX_AGE = 24 * 3600


async def read_pdf_upload(file: UploadFile | None) -> tuple[bytes, str]:
    if file is None or not file.filename:
        raise AppError(400, "Please choose a PDF file to upload.", {"pdf": "No file selected."})
    data = await file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise AppError(413, "The PDF is larger than 5 MB.", {"pdf": "Maximum size is 5 MB."})
    if not data.startswith(b"%PDF-"):
        raise AppError(400, "That file is not a PDF.", {"pdf": "Only PDF files are accepted."})
    name = (file.filename or "upload.pdf").replace("\\", "/").split("/")[-1][:200]
    return data, name


def process_upload(user: User, data: bytes, filename: str) -> tuple[ExtractionResult, str]:
    if not user.is_creator:
        raise AppError(403, "Only users with the Creator role can upload purchase orders.")
    try:
        result = extract_pdf(data)
    except InvalidPDF as e:
        log.info("Rejected invalid PDF from user=%s: %s", user.username, e)
        raise AppError(400, "The file could not be opened as a PDF (it may be damaged or "
                       "password-protected).", {"pdf": "Invalid or protected PDF."})
    key = new_key(filename)
    try:
        storage.upload(key, data)
    except StorageError:
        raise AppError(502, "The PDF could not be saved to file storage. Please try again in a "
                       "minute; if it keeps failing, tell the administrator.")
    log.info("PDF stored key=%s user=%s bytes=%d method=%s", key, user.username, len(data), result.method)
    token = _signer.dumps({"k": key, "f": filename, "m": result.method, "u": user.id})
    return result, token


def read_upload_token(token: str | None, user: User) -> dict | None:
    if not token:
        return None
    try:
        payload = _signer.loads(token, max_age=TOKEN_MAX_AGE)
    except BadSignature:
        raise AppError(400, "The uploaded file reference is invalid or has expired; please upload the PDF again.")
    if payload.get("u") != user.id:
        raise AppError(403, "That uploaded file belongs to another user.")
    return {"key": payload["k"], "filename": payload["f"], "method": payload["m"]}
