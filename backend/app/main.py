"""InvoiceFlow API entrypoint."""
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import audit, db, demo, storage
from .routes import router
from .auth import User, current_user, require_role
from .config import get_settings

log = logging.getLogger("invoiceflow")
settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    await db.connect()
    yield
    await db.disconnect()


app = FastAPI(
    title="InvoiceFlow API",
    lifespan=lifespan,
    # No public API docs in production.
    docs_url=None if settings.is_prod else "/api/docs",
    redoc_url=None,
    openapi_url=None if settings.is_prod else "/api/openapi.json",
)

# Bearer tokens, not cookies -> no credentials needed, which also rules out CSRF.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH"],
    expose_headers=["Content-Disposition"],
    allow_headers=["Authorization", "Content-Type"],
    max_age=600,
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    if settings.is_prod:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


# --- Error handling: clean messages out, details only in server logs ---------
@app.exception_handler(StarletteHTTPException)
async def http_error(_: Request, exc: StarletteHTTPException):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError):
    fields = [".".join(str(p) for p in e["loc"][1:]) or "body" for e in exc.errors()]
    return JSONResponse({"error": "Invalid request", "fields": fields}, status_code=422)


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception):
    log.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse({"error": "Internal server error"}, status_code=500)


# --- Routes ------------------------------------------------------------------
@app.get("/api/health")
async def health():
    await db.pool().fetchval("select 1")
    return {"status": "ok"}


@app.get("/api/me")
async def me(user: User = Depends(current_user)):
    return {"id": str(user.id), "email": user.email, "full_name": user.full_name, "role": user.role}


@app.get("/api/settings")
async def get_settings_route(_: User = Depends(current_user)):
    rows = await db.pool().fetch("select key, value, description, updated_at from settings order by key")
    return [dict(r) for r in rows]


@app.get("/api/vendors")
async def list_vendors(_: User = Depends(current_user)):
    rows = await db.pool().fetch(
        """select id, code, name, aliases, gstin, bank_account_last4, bank_ifsc, status
           from vendors order by code""")
    return [dict(r) for r in rows]


@app.get("/api/pos")
async def list_pos(_: User = Depends(current_user)):
    rows = await db.pool().fetch(
        """select po.id, po.po_number, po.issued_on, po.status, po.total_amount,
                  v.code as vendor_code, v.name as vendor_name,
                  u.approved_amount, u.pending_amount, u.remaining_amount
           from purchase_orders po
           join vendors v on v.id = po.vendor_id
           join po_utilisation u on u.po_id = po.id
           order by po.po_number""")
    return [dict(r) for r in rows]


@app.get("/api/audit/verify")
async def verify_audit(_: User = Depends(require_role("admin", "approver"))):
    return await audit.verify(db.pool())


@app.post("/api/demo/reset")
async def reset_demo(user: User = Depends(require_role("admin"))):
    await storage.remove_all()
    return await demo.reset(user.id)


app.include_router(router)
