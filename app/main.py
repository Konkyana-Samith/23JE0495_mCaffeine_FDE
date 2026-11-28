import logging
import time
import uuid
from urllib.parse import quote, urlparse

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app.core import db as db_module
from app.core.config import settings
from app.core.errors import AppError, LoginRequired
from app.core.log_config import setup_logging
from app.core.templating import templates

setup_logging()
log = logging.getLogger("app")

app = FastAPI(title="PEP Brands PO Manager", docs_url="/api/docs", redoc_url=None,
              openapi_url="/api/openapi.json")


def _is_api(request: Request) -> bool:
    return request.url.path.startswith("/api/")


@app.middleware("http")
async def origin_check_and_log(request: Request, call_next):
    """Log every request with a request id; refuse cross-site state-changing
    requests (CSRF defence in addition to the SameSite=Lax session cookie)."""
    rid = uuid.uuid4().hex[:10]
    request.state.request_id = rid
    start = time.perf_counter()
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("origin") or request.headers.get("referer")
        host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
        if origin and urlparse(origin).netloc and urlparse(origin).netloc != host:
            log.warning("rid=%s blocked cross-origin %s %s origin=%s host=%s",
                        rid, request.method, request.url.path, origin, host)
            return JSONResponse({"detail": "Cross-site request refused."}, status_code=403)
    response = await call_next(request)
    ms = (time.perf_counter() - start) * 1000
    uid = request.scope.get("session", {}).get("uid") if "session" in request.scope else None
    if request.url.path != "/health" or response.status_code != 200:
        log.info("rid=%s %s %s -> %s %.0fms uid=%s", rid, request.method, request.url.path,
                 response.status_code, ms, uid)
    response.headers["X-Request-ID"] = rid
    return response


# Added after the logging middleware so that it runs first (outermost).
app.add_middleware(SessionMiddleware, secret_key=settings.session_secret,
                   session_cookie="po_session", max_age=8 * 3600, same_site="lax",
                   https_only=settings.is_production)

app.mount("/static", StaticFiles(directory=str(__import__("pathlib").Path(__file__).parent / "static")),
          name="static")


def _error_page(request: Request, status: int, message: str):
    return templates.TemplateResponse(request, "error.html", {
        "status": status, "message": message, "request_id": getattr(request.state, "request_id", ""),
        "user": None}, status_code=status)


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError):
    if _is_api(request):
        body = {"detail": exc.message}
        if exc.field_errors:
            body["field_errors"] = exc.field_errors
        if exc.checks:
            body["checks"] = [c.__dict__ for c in exc.checks]
        return JSONResponse(body, status_code=exc.status)
    return _error_page(request, exc.status, exc.message)


@app.exception_handler(LoginRequired)
async def login_required_handler(request: Request, exc: LoginRequired):
    return RedirectResponse(f"/login?next={quote(exc.next_path)}", status_code=303)


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException):
    msg = {404: "Page not found.", 405: "Method not allowed."}.get(exc.status_code, str(exc.detail))
    if _is_api(request):
        return JSONResponse({"detail": msg}, status_code=exc.status_code)
    return _error_page(request, exc.status_code, msg)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    log.info("rid=%s request validation error: %s", getattr(request.state, "request_id", ""),
             exc.errors()[:3])
    msg = "The request was missing required data or had the wrong format."
    if _is_api(request):
        return JSONResponse({"detail": msg, "errors": [
            {"loc": e.get("loc"), "msg": e.get("msg")} for e in exc.errors()]}, status_code=422)
    return _error_page(request, 422, msg)


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    rid = getattr(request.state, "request_id", "")
    log.exception("rid=%s UNHANDLED ERROR on %s %s: %s", rid, request.method, request.url.path, exc)
    msg = f"Something went wrong on our side. Please try again; if it keeps happening, quote reference {rid}."
    if _is_api(request):
        return JSONResponse({"detail": msg, "request_id": rid}, status_code=500)
    return _error_page(request, 500, msg)


@app.api_route("/health", methods=["GET", "HEAD"])
def health():
    """OK only if the app can actually query the database."""
    try:
        db_module.check_database(db_module.engine)
    except Exception as e:
        log.error("HEALTH CHECK FAILED: database unreachable: %s: %s", type(e).__name__, str(e)[:300])
        return JSONResponse({"status": "error", "database": "unreachable"}, status_code=503)
    return {"status": "ok", "database": "ok"}


from app.routes import api as routes_api, web as routes_web  # noqa: E402

app.include_router(routes_api.router)
app.include_router(routes_web.router)

if settings.storage_backend == "memory":
    from app.services.storage import storage

    @app.get("/_test_storage/{key:path}", include_in_schema=False)
    def _test_storage(key: str):
        data = storage.objects.get(key)
        if data is None:
            return Response(status_code=404)
        return Response(data, media_type="application/pdf")
