# PEP Brands – Purchase Order Manager

**Name:** Konkyana Samith · **Admission number:** 23JE0495
**Live URL:** https://pep-po-manager-fvds.onrender.com (free tier: the first request after idling can take 30–60 s)
**Repository:** https://github.com/Konkyana-Samith/23JE0495_mCaffeine_FDE
**AI transcript:** [`/ai-session/`](ai-session/) · share link: `<SHARE LINK>`

A small internal tool that replaces the inbox-and-spreadsheet PO process. Creators upload a PO PDF (or type it in), the app reads digital PDFs, checks the maths and duplicates, and an approver who did **not** create the PO approves it or rejects it with a reason. Every step is recorded.

## Demo logins

| Username | Password | Role(s) |
|---|---|---|
| `creator1` | `Creator1@PEP2026` | Creator |
| `creator2` | `Creator2@PEP2026` | Creator |
| `approver1` | `Approver1@PEP2026` | Approver |
| `lead1` | `Lead1@PEP2026` | Creator + Approver (still cannot decide own POs) |

These are demo credentials, seeded by `python -m app.seed` and stored only as bcrypt hashes.

## What works

- **Core A:** login/logout (bcrypt, signed session cookie); roles; `DRAFT → SUBMITTED → APPROVED / REJECTED → (edit) → SUBMITTED`; every rule enforced in `app/services/workflow.py` for both the HTML pages and the JSON API. Approve/reject is atomic (`UPDATE … WHERE status='SUBMITTED' AND created_by <> :me`), so two concurrent approvals cannot both succeed (tested with 6 parallel requests). Append-only action history (CREATE, EDIT, SUBMIT, APPROVE, REJECT, RESUBMIT), with a Postgres trigger that rejects any `UPDATE`/`DELETE` on `po_actions`.
- **Core B:** Render web service, Supabase Postgres, original PDFs in a **private** Supabase Storage bucket opened through 5-minute signed URLs, `/health` (runs `SELECT 1`; returns 503 if the database is unreachable), friendly error pages with a reference id (no stack traces), timestamped UTC logs to stdout, all secrets in environment variables.
- **Part 1, Level 1 and Level 2:** both done for digital PDFs. The app reads the PO number, date, vendor and printed total, plus every line item (SKU, description, qty, unit price, line total, including descriptions that wrap onto a second line), into an editable review form. The extraction method is saved and shown.
- **Checks (server-side, re-run on submit):** required fields; positive qty and price; qty × price = line total (±₹1); sum of lines = PO total (±₹1); "Line items not checked" when there are none; duplicate PO number blocked by a database `UNIQUE` constraint without revealing the owner. Failing fields are highlighted. A PO with a failed check can be saved as a draft but **cannot be submitted**.
- **Formats:** `₹1,24,500.00`, `Rs. 124500`, `INR 1,24,500`, `124,500`; dates `15-11-2026`, `15/11/2026`, `15.11.2026`, `15 Nov 2026` (day-month-year). Money is stored as integer paise and quantities as `NUMERIC`; no floats. Dates are stored as ISO `DATE` and shown as `DD-MM-YYYY`. Timestamps are stored as UTC `timestamptz` and shown in IST.

**Results on the four provided samples** (automated in `tests/test_pdf.py`):

| Sample | Result |
|---|---|
| `sample_1_digital.pdf` | PO-2026-001, 15-11-2026, ABC Industries, ₹2,54,200.00, all 5 items (wrapped description joined); checks pass |
| `sample_2_mismatch.pdf` | PO-2026-003 (label "P.O. #", date "20.11.2026", "INR" amounts); lines ₹1,24,500 vs printed ₹1,42,500 → **flagged, submit blocked** |
| `sample_3_resent.pdf` | Read correctly, but PO-2026-001 already exists → **rejected as duplicate** |
| `sample_4_garbled.pdf` | Detected as an **unreadable text layer**; nothing pre-filled; manual entry offered and the PDF is still stored |

## Architecture and request journey

```
 Browser (Jinja2 HTML forms / or curl → /api/*)
    │  HTTPS, signed session cookie (HttpOnly, Secure, SameSite=Lax)
    ▼
 Render web service: FastAPI + Uvicorn
    ├─ SessionMiddleware → who is the user?            (app/core/security.py)
    ├─ app/routes/web.py, api.py → thin HTTP layer
    ├─ app/services/workflow.py → ALL permission + state rules
    ├─ app/services/validation.py → maths / required / format checks
    ├─ app/services/extraction.py → PyMuPDF text layer → fields + line items
    ├──────────────► Supabase Storage (private bucket "po-pdfs", signed URLs)
    └──────────────► Supabase Postgres (users, user_roles, purchase_orders,
                                        po_line_items, po_actions)
```

**Clicking "Upload and read":** (1) the browser posts the PDF as multipart to `POST /pos/upload`. (2) The backend checks the session (no session → redirect to login, or 401 on `/api/pos/extract`) and the Creator role (403), then the size (≤5 MB → else 413) and the `%PDF-` signature. (3) PyMuPDF reads the text layer, and `assess_text` decides whether it is readable. (4) The original bytes are uploaded to Supabase Storage under a random key (`pos/<uuid>.pdf`). (5) The response is the review form, pre-filled, with check results and a **signed upload token** (HMAC over storage key + user id) in a hidden field. (6) "Save" posts the form to `POST /pos/new`. The server verifies the token belongs to this user, re-validates everything, and `INSERT`s the PO, line items and a `CREATE` history row in one transaction; the `UNIQUE` constraint rejects duplicates. (7) The browser is redirected to the PO page. "Open original PDF" calls `/pos/{id}/pdf`, which re-checks access and redirects to a 5-minute signed Storage URL.

## Access control: 401 / 403 / 404 and where checks live

- **401:** any `/api/*` call without a valid session (`app/core/security.py: api_user`). HTML pages instead redirect to `/login` (`web_user`).
- **404 for another creator's PO.** I chose 404 rather than 403 so IDs cannot be probed to learn which POs exist; a missing PO and a forbidden one give the same response. Visibility is decided in one function, `workflow._visible`: a PO's creator can see it, and an Approver can see any non-DRAFT PO. Drafts stay private to their creator.
- **403:** the user can see the PO but may not do the action. Examples: a non-Approver tries to approve or reject; anyone tries to approve or reject a PO they created (including `lead1`); an Approver tries to edit contents; a user without the Creator role tries to create or upload.
- **409:** wrong state, such as editing a SUBMITTED or APPROVED PO, a second approve or reject, or a duplicate PO number. **400:** rejection without a reason. **422:** validation failures, with `field_errors`.
- Checks are in `app/services/workflow.py` (`get_po`, `_require_owner_editable`, `submit_po`, `decide_po`). The UI hides buttons only as a convenience. State-changing requests from another origin are refused (Origin check in `app/main.py`).

## Readable vs unreadable PDFs, and OCR

`app/services/extraction.py: assess_text` treats a PDF as **unreadable** if it has under 20 non-space characters (a scan), **or** if under 85 % of the characters are plain printable ASCII/₹, **or** if fewer than two PO vocabulary words appear ("purchase", "order", "total", "qty", "vendor", …). This catches sample 4, which has plenty of characters but no real words. Unreadable PDFs get a clear message and an empty form. Readable PDFs with missing fields get a warning for each missing field.

**OCR (not implemented):** I would rasterise each page at about 300 dpi with PyMuPDF (`page.get_pixmap`), deskew it, and run Tesseract (`pytesseract`, `eng`) or a hosted OCR API. The OCR text would then go through the same `extract_header` and `extract_items` and the same checks. OCR typically confuses O/0, l/1, `,`/`.` and drops ₹. The line-maths and total checks catch most numeric misreads, so OCR-sourced POs would be marked `ocr` and every field would need review. Render's free native runtime cannot `apt install tesseract`, so OCR would need a Docker deploy or an external OCR service.

## Diagnosing "the Approve button is failing"

1. Open `<RENDER URL>/health`. A **503** means the database is unreachable: check whether the Supabase project is paused (resume it in the dashboard) and whether `DATABASE_URL` in Render → Environment is correct.
2. Open **Render → Logs** and search for `approve`. Every request is logged as `rid=<id> POST /pos/42/approve -> 403 …`, and the error page shows the same reference id. Denials are logged with their reason (`DENIED approve of own PO`, `non-approver`, `CONFLICT … status changed concurrently`). Crashes are logged as `UNHANDLED ERROR` with a traceback.
3. A **403** means the user lacks the Approver role or created the PO. A **409** means the PO is not SUBMITTED. A **500** with `psycopg` errors points to the database or config (rotated password, pooler URL). Check the `SUPABASE_*` variables for PDF problems.

## Run locally

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env    # fill in DATABASE_URL (any Postgres), SESSION_SECRET, Supabase values
set -a; . ./.env; set +a
python -m app.init_db   # create tables, constraints, append-only trigger, RLS, storage bucket
python -m app.seed      # create/reset the 4 demo users (idempotent)
uvicorn app.main:app --reload   # http://localhost:8000
```

For local work without Supabase Storage, set `STORAGE_BACKEND=memory` (files are lost on restart; production refuses this setting).

**Tests** (need a throwaway Postgres; tables are truncated):
`TEST_DATABASE_URL=postgresql://user:pass@localhost/po_test pytest -q`. There are 91 tests, covering all 14 required rules plus parsing, the four samples, concurrency and page rendering.

**Environment variables:** `APP_ENV` (`production` on Render), `DATABASE_URL`, `SESSION_SECRET` (32+ chars; Render generates it), `STORAGE_BACKEND` (`supabase`), `SUPABASE_URL`, `SUPABASE_SERVICE_KEY` (service_role or `sb_secret_…`, server-side only), `SUPABASE_BUCKET` (`po-pdfs`). See `.env.example`; no real values are committed.

**Database setup:** `app/init_db.py` is idempotent and runs on every deploy before the server starts (see `render.yaml`). It creates the tables (SQLAlchemy models in `app/models.py`), the unique and check constraints, the append-only trigger and RLS (which closes Supabase's auto-generated REST API on these tables), and the private bucket. I chose this over Alembic to keep the moving parts small; schema changes beyond additive ones would need Alembic.

## Code layout

```
app/
  main.py            app setup, middleware, error handlers, /health
  models.py          SQLAlchemy tables
  init_db.py         schema, append-only trigger, RLS, storage bucket
  seed.py            demo users
  core/              config, db engine, security (auth), errors, logging, templating
  services/          workflow (rules), validation, parsing, extraction, storage, uploads
  routes/            web.py (HTML pages), api.py (JSON API)
  templates/, static/
tests/               pytest suite (real Postgres)
samples/             the four assignment PDFs
```

## Key decisions and libraries

FastAPI, SQLAlchemy 2, psycopg 3, Jinja2, bcrypt, itsdangerous (via Starlette sessions), PyMuPDF and httpx. No starter template or UI library; there is about 30 lines of vanilla JS to add and remove line rows. Decisions:
- **Sessions:** server-signed cookies, 8-hour expiry.
- **Saving vs submitting:** a draft may be saved with failing maths so the creator can fix it later. Missing or invalid values block saving; failed checks block submit.
- **Line totals:** a blank line total is auto-calculated.
- **PO numbers:** uppercased, so `po-1` and `PO-1` count as duplicates.
- **No line items:** a PO with no line items may be submitted, but it shows "Line items not checked" to the approver.

## Known limitations and next steps

- No OCR (see above). Line-item parsing expects one row per item with `SKU … qty price amount`; templates without SKUs or with merged cells would need manual entry or table detection (`page.find_tables()`).
- An uploaded PDF that is never saved leaves an orphan object in storage. Next step: a cleanup job.
- No login rate limiting, password change or user admin. The Render free tier sleeps, and the Supabase free tier pauses after about 7 days of inactivity.
- Next: OCR via Docker and Tesseract; an email notification to approvers; an approval limit per role (for example above ₹5 lakh); Alembic migrations; CSRF tokens in addition to the SameSite cookie and Origin check.
