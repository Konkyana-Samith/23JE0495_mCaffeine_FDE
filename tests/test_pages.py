"""Every page renders for the right roles, and the HTML form flow works end to end."""
from .conftest import create, login, submitted


def test_pages_render_for_each_role(creator1, approver1, lead1):
    po = submitted(creator1, number="PO-PG-1")
    draft = create(creator1, number="PO-PG-2")
    for path in ("/pos", "/pos/new", f"/pos/{po['id']}", f"/pos/{draft['id']}",
                 f"/pos/{draft['id']}/edit"):
        r = creator1.get(path)
        assert r.status_code == 200, path
    assert creator1.get("/approvals").status_code == 403
    r = approver1.get("/approvals")
    assert r.status_code == 200 and "PO-PG-1" in r.text and "PO-PG-2" not in r.text
    r = approver1.get(f"/pos/{po['id']}")
    assert "Approve" in r.text and "Reason for rejection" in r.text and "Edit" not in r.text
    assert approver1.get("/pos", follow_redirects=False).headers["location"] == "/approvals"
    assert lead1.get("/pos").status_code == 200 and lead1.get("/approvals").status_code == 200
    own = submitted(lead1, number="PO-PG-3")
    r = lead1.get(f"/pos/{own['id']}")
    assert "you cannot approve or reject" in r.text and 'action="/pos/%d/approve"' % own["id"] not in r.text


def _d(pairs):
    out = {}
    for k, v in pairs:
        out.setdefault(k, []).append(v)
    return out


def test_html_form_create_edit_submit_reject_resubmit(anon):
    c = login("creator1")
    form = [("po_number", "PO-HTML-1"), ("po_date", "15/11/2026"), ("vendor_name", "ABC"),
            ("document_total", "₹1,24,500.00"), ("intent", "save"),
            ("sku", "MC-001"), ("description", "Body Wash"), ("quantity", "500"),
            ("unit_price", "120"), ("line_total", ""),
            ("sku", "MC-014"), ("description", "Scrub"), ("quantity", "300"),
            ("unit_price", "95"), ("line_total", "28,500"),
            ("sku", ""), ("description", ""), ("quantity", ""), ("unit_price", ""), ("line_total", "")]
    r = c.post("/pos/new", data=_d(form))
    # Mismatch (88,500 vs 1,24,500): saved as draft, flagged.
    assert r.status_code == 200 and "saved as DRAFT" in r.text
    assert "Submission is blocked" in r.text
    pid = int(r.url.path.rsplit("/", 1)[1])
    r = c.post(f"/pos/{pid}/submit")
    assert "cannot be submitted" in r.text
    # Fix the total and save-and-submit in one go.
    fixed = [(k, "88500" if k == "document_total" else ("submit" if k == "intent" else v)) for k, v in form]
    r = c.post(f"/pos/{pid}/edit", data=_d(fixed))
    assert "submitted for approval" in r.text and "SUBMITTED" in r.text

    a = login("approver1")
    r = a.post(f"/pos/{pid}/reject", data={"reason": "Wrong vendor"})
    assert "rejected" in r.text and "Wrong vendor" in r.text
    r = c.get(f"/pos/{pid}/edit")
    assert "Rejected by approver1" in r.text and "Wrong vendor" in r.text
    fixed = [(k, "ABC Industries" if k == "vendor_name" else v) for k, v in fixed]
    r = c.post(f"/pos/{pid}/edit", data=_d(fixed))
    assert "RESUBMIT" in r.text
    r = a.post(f"/pos/{pid}/approve")
    assert "approved" in r.text and "APPROVED" in r.text


def test_html_form_shows_field_errors(creator1):
    r = creator1.post("/pos/new", data={"po_number": "", "po_date": "99-99-2026", "vendor_name": "",
                                        "document_total": "", "sku": "A", "description": "x",
                                        "quantity": "-2", "unit_price": "abc", "line_total": ""})
    assert r.status_code == 422
    for msg in ("PO number is required", "Enter the date as DD-MM-YYYY", "Vendor name is required",
                "PO total is required", "Quantity must be positive", "Unit price must be a positive"):
        assert msg in r.text, msg
    assert r.text.count("invalid") >= 6


def test_html_duplicate_message(creator1, creator2):
    create(creator1, number="PO-HD-1")
    r = creator2.post("/pos/new", data={"po_number": "PO-HD-1", "po_date": "01-01-2026",
                                        "vendor_name": "X", "document_total": "1"})
    assert r.status_code == 409 and "already exists" in r.text and "creator1" not in r.text


def test_login_redirects_to_role_home(anon):
    from .conftest import PASSWORDS
    r = anon.post("/login", data={"username": "approver1", "password": PASSWORDS["approver1"]},
                  follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/approvals"
    r = anon.post("/login", data={"username": "creator1", "password": PASSWORDS["creator1"],
                                  "next": "//evil.example"}, follow_redirects=False)
    assert r.headers["location"] == "/pos"
