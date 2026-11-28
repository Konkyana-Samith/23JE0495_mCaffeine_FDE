"""The business rules from the brief, tested through the HTTP API (the same
path curl/Postman would take), plus a few through the HTML pages."""
import threading

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, InternalError, ProgrammingError

from app.core.db import SessionLocal, engine
from app.models import DRAFT, SUBMITTED, PurchaseOrder, User

from .conftest import create, good_po, login, submitted


# 1. Invalid credentials are rejected ---------------------------------------
def test_invalid_credentials_rejected(anon):
    assert anon.post("/api/login", json={"username": "creator1", "password": "wrong"}).status_code == 401
    assert anon.post("/api/login", json={"username": "nobody", "password": "x"}).status_code == 401
    assert anon.get("/api/me").status_code == 401  # no session was created
    r = anon.post("/login", data={"username": "creator1", "password": "wrong"})
    assert r.status_code == 401 and "Invalid username or password" in r.text


def test_valid_login_and_logout(creator1):
    assert creator1.get("/api/me").json()["roles"] == ["CREATOR"]
    creator1.post("/api/logout")
    assert creator1.get("/api/me").status_code == 401


@pytest.mark.parametrize("method,path", [
    ("get", "/api/pos"), ("post", "/api/pos"), ("get", "/api/pos/1"), ("put", "/api/pos/1"),
    ("post", "/api/pos/1/submit"), ("post", "/api/pos/1/approve"), ("post", "/api/pos/1/reject"),
    ("get", "/api/pos/1/history"), ("get", "/api/pos/1/pdf"), ("get", "/api/approvals"),
    ("post", "/api/pos/extract"),
])
def test_unauthenticated_api_gets_401(anon, method, path):
    assert getattr(anon, method)(path).status_code == 401


@pytest.mark.parametrize("path", ["/pos", "/approvals", "/pos/new", "/pos/1", "/pos/1/edit"])
def test_unauthenticated_pages_redirect_to_login(anon, path):
    r = anon.get(path, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")


# 2. A creator cannot access another creator's PO --------------------------
def test_creator_cannot_access_other_creators_po(creator1, creator2):
    po = create(creator1)
    pid = po["id"]
    assert creator2.get(f"/api/pos/{pid}").status_code == 404
    assert creator2.put(f"/api/pos/{pid}", json=good_po("PO-HACK")).status_code == 404
    assert creator2.post(f"/api/pos/{pid}/submit").status_code == 404
    assert creator2.get(f"/api/pos/{pid}/history").status_code == 404
    assert creator2.get(f"/api/pos/{pid}/pdf").status_code == 404
    assert creator2.get(f"/pos/{pid}").status_code == 404
    assert creator2.get(f"/pos/{pid}/edit").status_code == 404
    assert pid not in [p["id"] for p in creator2.get("/api/pos").json()]
    # Same 404 as a PO that does not exist: existence is not revealed.
    assert creator2.get("/api/pos/999999").json() == creator2.get(f"/api/pos/{pid}").json()
    # Even once submitted, a plain creator still cannot see it.
    creator1.post(f"/api/pos/{pid}/submit")
    assert creator2.get(f"/api/pos/{pid}").status_code == 404


# 3. A creator cannot approve or reject -------------------------------------
def test_creator_cannot_approve_or_reject(creator1, creator2):
    po = submitted(creator1)
    assert creator2.post(f"/api/pos/{po['id']}/approve").status_code == 403
    assert creator2.post(f"/api/pos/{po['id']}/reject", json={"reason": "x"}).status_code == 403
    assert creator1.post(f"/api/pos/{po['id']}/approve").status_code == 403
    assert creator2.get("/api/approvals").status_code == 403
    assert creator1.get(f"/api/pos/{po['id']}").json()["status"] == SUBMITTED


# 4. An approver cannot approve their own PO --------------------------------
def test_approver_cannot_approve_own_po(approver1):
    # approver1 has no Creator role, so plant a PO owned by them directly in the
    # database to prove the self-approval rule does not depend on roles.
    with SessionLocal() as db:
        uid = db.query(User).filter_by(username="approver1").one().id
        po = PurchaseOrder(po_number="PO-SELF-1", po_date=__import__("datetime").date(2026, 11, 1),
                           vendor_name="V", document_total_paise=100, calculated_total_paise=0,
                           status=SUBMITTED, created_by=uid)
        db.add(po)
        db.commit()
        pid = po.id
    assert approver1.post("/api/pos", json=good_po()).status_code == 403  # cannot create
    assert approver1.post(f"/api/pos/{pid}/approve").status_code == 403
    assert approver1.post(f"/api/pos/{pid}/reject", json={"reason": "no"}).status_code == 403
    assert approver1.get(f"/api/pos/{pid}").json()["status"] == SUBMITTED


# 5. lead1 cannot approve or reject a PO they created -----------------------
def test_lead1_cannot_decide_own_po_but_others_can(lead1, approver1, creator1):
    own = submitted(lead1, number="PO-LEAD-1")
    r = lead1.post(f"/api/pos/{own['id']}/approve")
    assert r.status_code == 403 and "you created" in r.json()["detail"]
    assert lead1.post(f"/api/pos/{own['id']}/reject", json={"reason": "self"}).status_code == 403
    assert lead1.get(f"/api/pos/{own['id']}").json()["status"] == SUBMITTED
    # The HTML form route enforces the same rule.
    assert lead1.post(f"/pos/{own['id']}/approve").status_code == 403
    # lead1 can still decide someone else's PO, and approver1 can decide lead1's.
    other = submitted(creator1, number="PO-C1-1")
    assert lead1.post(f"/api/pos/{other['id']}/approve").json()["status"] == "APPROVED"
    assert approver1.post(f"/api/pos/{own['id']}/approve").json()["status"] == "APPROVED"


# 6. Only submitted POs can be approved or rejected; second decision fails --
def test_only_submitted_can_be_decided(creator1, approver1, lead1):
    draft = create(creator1, number="PO-D-1")
    # A DRAFT is private to its creator, so an approver gets 404 (not visible).
    assert approver1.post(f"/api/pos/{draft['id']}/approve").status_code == 404
    po = submitted(creator1, number="PO-D-2")
    assert approver1.post(f"/api/pos/{po['id']}/approve").status_code == 200
    second = approver1.post(f"/api/pos/{po['id']}/approve")
    assert second.status_code == 409
    assert lead1.post(f"/api/pos/{po['id']}/reject", json={"reason": "late"}).status_code == 409
    rej = submitted(creator1, number="PO-D-3")
    assert approver1.post(f"/api/pos/{rej['id']}/reject", json={"reason": "bad"}).status_code == 200
    assert approver1.post(f"/api/pos/{rej['id']}/approve").status_code == 409
    assert approver1.post(f"/api/pos/{rej['id']}/reject", json={"reason": "again"}).status_code == 409


def test_concurrent_approvals_only_one_succeeds(creator1):
    po = submitted(creator1, number="PO-RACE-1")
    clients = [login("approver1"), login("lead1")] * 3
    results = []
    barrier = threading.Barrier(len(clients))

    def go(c):
        barrier.wait()
        results.append(c.post(f"/api/pos/{po['id']}/approve").status_code)

    threads = [threading.Thread(target=go, args=(c,)) for c in clients]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results).count(200) == 1, results
    assert all(s == 409 for s in results if s != 200), results
    hist = creator1.get(f"/api/pos/{po['id']}/history").json()
    assert [h["action"] for h in hist].count("APPROVE") == 1


# 7. Rejection without a reason fails ---------------------------------------
def test_reject_requires_reason(creator1, approver1):
    po = submitted(creator1)
    for body in (None, {}, {"reason": ""}, {"reason": "   "}):
        r = approver1.post(f"/api/pos/{po['id']}/reject", json=body)
        assert r.status_code == 400, body
    assert approver1.post(f"/pos/{po['id']}/reject", data={"reason": " "},
                          follow_redirects=False).status_code == 303  # flashed error
    assert approver1.get(f"/api/pos/{po['id']}").json()["status"] == SUBMITTED


# 8. A rejected PO can be edited and resubmitted by its creator --------------
def test_rejected_po_edit_and_resubmit(creator1, approver1):
    po = submitted(creator1, number="PO-R-1")
    approver1.post(f"/api/pos/{po['id']}/reject", json={"reason": "Wrong vendor name"})
    # The approver cannot edit contents.
    assert approver1.put(f"/api/pos/{po['id']}", json=good_po("PO-R-1")).status_code == 403
    r = creator1.put(f"/api/pos/{po['id']}", json=good_po("PO-R-1", vendor_name="ABC Industries Pvt Ltd"))
    assert r.status_code == 200 and r.json()["status"] == "REJECTED"
    r = creator1.post(f"/api/pos/{po['id']}/submit")
    assert r.status_code == 200 and r.json()["status"] == SUBMITTED
    assert r.json()["id"] == po["id"] and r.json()["vendor_name"] == "ABC Industries Pvt Ltd"
    assert [h["action"] for h in r.json()["history"]] == ["CREATE", "SUBMIT", "REJECT", "EDIT", "RESUBMIT"]
    assert approver1.post(f"/api/pos/{po['id']}/approve").status_code == 200


def test_submitted_po_is_locked(creator1):
    po = submitted(creator1)
    assert creator1.put(f"/api/pos/{po['id']}", json=good_po()).status_code == 409
    assert creator1.post(f"/api/pos/{po['id']}/submit").status_code == 409


# 9. An approved PO cannot be modified --------------------------------------
def test_approved_po_cannot_be_modified(creator1, approver1):
    po = submitted(creator1)
    approver1.post(f"/api/pos/{po['id']}/approve")
    assert creator1.put(f"/api/pos/{po['id']}", json=good_po(vendor_name="Changed")).status_code == 409
    assert creator1.post(f"/api/pos/{po['id']}/submit").status_code == 409
    assert approver1.put(f"/api/pos/{po['id']}", json=good_po()).status_code == 403
    assert approver1.post(f"/api/pos/{po['id']}/reject", json={"reason": "x"}).status_code == 409
    assert creator1.get(f"/pos/{po['id']}/edit").status_code == 409
    after = creator1.get(f"/api/pos/{po['id']}").json()
    assert after["status"] == "APPROVED" and after["vendor_name"] == "ABC Industries"


# 10. Duplicate PO numbers are rejected at the database level ---------------
def test_duplicate_po_number_rejected_by_database(creator1, creator2):
    create(creator1, number="PO-DUP-1")
    # Through the API, for a different creator: 409, without revealing the owner.
    r = creator2.post("/api/pos", json=good_po("po-dup-1"))  # case-normalised
    assert r.status_code == 409
    assert "already exists" in r.json()["detail"]
    assert "creator1" not in r.text and "ABC" not in r.text
    # Directly against the database, bypassing all application checks.
    with SessionLocal() as db:
        uid = db.query(User).filter_by(username="creator2").one().id
        db.add(PurchaseOrder(po_number="PO-DUP-1", po_date=__import__("datetime").date(2026, 1, 1),
                             vendor_name="X", document_total_paise=1, calculated_total_paise=0,
                             status=DRAFT, created_by=uid))
        with pytest.raises(IntegrityError) as e:
            db.commit()
        assert "uq_purchase_orders_po_number" in str(e.value)
    # Renaming another PO to an existing number is blocked too.
    other = create(creator2, number="PO-DUP-2")
    assert creator2.put(f"/api/pos/{other['id']}", json=good_po("PO-DUP-1")).status_code == 409


# 11. Incorrect line totals and document totals block submission ------------
def test_wrong_totals_block_submission(creator1):
    bad_doc = create(creator1, number="PO-M-1", document_total="₹1,42,500.00")  # sample 2 scenario
    r = creator1.post(f"/api/pos/{bad_doc['id']}/submit")
    assert r.status_code == 422
    assert any(c["name"] == "po_maths" and c["status"] == "fail" for c in r.json()["checks"])
    assert "document_total" in r.json()["field_errors"]

    items = good_po()["items"]
    items[0]["line_total"] = "₹6,000.00"
    bad_line = create(creator1, number="PO-M-2", items=items, document_total="70500")
    r = creator1.post(f"/api/pos/{bad_line['id']}/submit")
    assert r.status_code == 422 and "items.0.line_total" in r.json()["field_errors"]
    assert creator1.get(f"/api/pos/{bad_line['id']}").json()["status"] == DRAFT

    # Within ₹1 is accepted.
    ok = create(creator1, number="PO-M-3", document_total="124500.99")
    assert creator1.post(f"/api/pos/{ok['id']}/submit").status_code == 200


def test_validation_errors_identify_fields(creator1):
    r = creator1.post("/api/pos", json={"po_number": "", "po_date": "31-02-2026", "vendor_name": "",
                                        "document_total": "abc", "items": [
                                            {"description": "x", "quantity": "-1", "unit_price": "0"}]})
    assert r.status_code == 422
    fe = r.json()["field_errors"]
    for f in ("po_number", "po_date", "vendor_name", "document_total", "items.0.quantity", "items.0.unit_price"):
        assert f in fe, f


def test_no_line_items_shows_not_checked(creator1):
    po = create(creator1, number="PO-NOITEMS", items=[])
    checks = creator1.get(f"/api/pos/{po['id']}").json()["checks"]
    assert checks == [{"name": "line_items", "status": "not_checked", "field": None,
                       "message": checks[0]["message"]}]
    assert checks[0]["message"].startswith("Line items not checked")
    assert "Line items not checked" in creator1.get(f"/pos/{po['id']}").text


# 12. Every required workflow action creates an audit entry -----------------
def test_audit_entries_for_every_action(creator1, approver1):
    po = submitted(creator1)
    approver1.post(f"/api/pos/{po['id']}/reject", json={"reason": "Price too high"})
    creator1.post(f"/api/pos/{po['id']}/submit")
    approver1.post(f"/api/pos/{po['id']}/approve")
    hist = approver1.get(f"/api/pos/{po['id']}/history").json()
    assert [(h["action"], h["actor"]) for h in hist] == [
        ("CREATE", "creator1"), ("SUBMIT", "creator1"), ("REJECT", "approver1"),
        ("RESUBMIT", "creator1"), ("APPROVE", "approver1")]
    assert hist[2]["remark"] == "Price too high"
    assert all(h["timestamp"] and h["po_id"] == po["id"] and h["actor_id"] for h in hist)
    assert "Price too high" in approver1.get(f"/pos/{po['id']}").text


def test_history_is_append_only_in_database(creator1):
    po = submitted(creator1)
    for stmt in ("UPDATE po_actions SET remark = 'tampered'", "DELETE FROM po_actions"):
        with pytest.raises((InternalError, ProgrammingError, Exception)) as e:
            with engine.begin() as c:
                c.execute(text(stmt))
        assert "append-only" in str(e.value)
    assert len(creator1.get(f"/api/pos/{po['id']}/history").json()) == 2


def test_failed_actions_do_not_create_audit_entries(creator1, creator2, approver1):
    po = submitted(creator1)
    creator2.post(f"/api/pos/{po['id']}/approve")
    approver1.post(f"/api/pos/{po['id']}/reject", json={"reason": ""})
    assert len(creator1.get(f"/api/pos/{po['id']}/history").json()) == 2


# 13. /health detects database connectivity problems ------------------------
def test_health_ok(anon):
    r = anon.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok", "database": "ok"}


def test_health_detects_database_down(anon, monkeypatch):
    from app.core import db as db_module
    broken = db_module.make_engine("postgresql+psycopg://nobody:x@127.0.0.1:1/none")
    monkeypatch.setattr(db_module, "engine", broken)
    r = anon.get("/health")
    assert r.status_code == 503 and r.json()["database"] == "unreachable"


def test_unexpected_errors_are_friendly(creator1, monkeypatch):
    from app.services import workflow as services

    def boom(*a, **k):
        raise RuntimeError("secret internal detail")
    monkeypatch.setattr(services, "list_own", boom)
    c = __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(
        __import__("app.main", fromlist=["app"]).app, raise_server_exceptions=False, cookies=creator1.cookies)
    r = c.get("/api/pos")
    assert r.status_code == 500 and "secret internal detail" not in r.text and "Traceback" not in r.text
    r = c.get("/pos")
    assert r.status_code == 500 and "Something went wrong" in r.text and "secret" not in r.text


def test_cross_origin_post_refused(creator1):
    po = create(creator1)
    r = creator1.post(f"/pos/{po['id']}/submit", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
