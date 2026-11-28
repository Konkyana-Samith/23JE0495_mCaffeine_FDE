"""PDF extraction on the four real assignment samples, and storage round-trip."""
import pytest

from app.services.extraction import METHOD_TEXT, METHOD_UNREADABLE, extract_pdf

from .conftest import SAMPLES


def _read(name):
    return (SAMPLES / name).read_bytes()


def test_sample_1_digital_full_extraction():
    r = extract_pdf(_read("sample_1_digital.pdf"))
    assert r.readable and r.method == METHOD_TEXT
    assert r.fields == {"po_number": "PO-2026-001", "po_date": "15-11-2026",
                        "vendor_name": "ABC Industries", "document_total": "254200.00"}
    assert [i["sku"] for i in r.items] == ["MC-001", "MC-014", "HY-203", "MC-027", "HY-118"]
    # Wrapped description joined back together.
    assert r.items[3]["description"] == "Coffee Body Scrub with Arabica Extract and Walnut Shell 250g"
    assert r.items[4] == {"sku": "HY-118", "description": "Vitamin C Face Serum 30ml",
                          "quantity": "400", "unit_price": "245.50", "line_total": "98200.00"}


def test_sample_2_mismatch_extracted_and_flagged():
    from app.services.validation import validate_po
    r = extract_pdf(_read("sample_2_mismatch.pdf"))
    assert r.fields["po_number"] == "PO-2026-003"  # label was "P.O. #"
    assert r.fields["po_date"] == "20-11-2026"     # printed as 20.11.2026
    assert r.fields["document_total"] == "142500.00"
    v = validate_po({**r.fields, "items": r.items})
    assert v.clean.calculated_total_paise == 124500_00
    assert [c.status for c in v.checks if c.name == "po_maths"] == ["fail"]
    assert not v.ok_to_submit


def test_sample_3_is_same_po_number_as_sample_1():
    r = extract_pdf(_read("sample_3_resent.pdf"))
    assert r.fields["po_number"] == "PO-2026-001" and r.fields["po_date"] == "15-11-2026"


def test_sample_4_garbled_detected_not_fabricated():
    r = extract_pdf(_read("sample_4_garbled.pdf"))
    assert not r.readable and r.method == METHOD_UNREADABLE
    assert r.fields == {} and r.items == []
    assert "garbled" in r.message


def test_blank_pdf_treated_as_scan():
    import pymupdf
    doc = pymupdf.open()
    doc.new_page()
    r = extract_pdf(doc.tobytes())
    assert not r.readable and "no text layer" in r.message


# --- through the app ------------------------------------------------------
def _upload(client, name):
    return client.post("/api/pos/extract",
                       files={"file": (name, _read(name), "application/pdf")})


def test_upload_flow_and_reopen_pdf(creator1, creator2, approver1):
    r = _upload(creator1, "sample_1_digital.pdf")
    assert r.status_code == 200
    ex = r.json()
    assert ex["readable"] and len(ex["line_items"]) == 5
    body = {**ex["fields"], "items": ex["line_items"], "upload_token": ex["upload_token"]}
    po = creator1.post("/api/pos", json=body)
    assert po.status_code == 201, po.text
    po = po.json()
    assert po["status"] == "DRAFT" and po["extraction_method"] == "text_layer" and po["has_pdf"]
    assert po["document_total"] == po["calculated_total"] == "254200.00"

    # 14. The uploaded PDF can be reopened through the application.
    r = creator1.get(f"/api/pos/{po['id']}/pdf", follow_redirects=False)
    assert r.status_code == 307
    pdf = creator1.get(r.headers["location"])
    assert pdf.content == _read("sample_1_digital.pdf")
    r = creator1.get(f"/pos/{po['id']}/pdf", follow_redirects=True)
    assert r.content == _read("sample_1_digital.pdf")
    # ...but not by another creator, and an approver only after submission.
    assert creator2.get(f"/api/pos/{po['id']}/pdf").status_code == 404
    assert approver1.get(f"/api/pos/{po['id']}/pdf").status_code == 404
    creator1.post(f"/api/pos/{po['id']}/submit")
    assert approver1.get(f"/api/pos/{po['id']}/pdf", follow_redirects=False).status_code == 307

    # sample 3 (re-sent copy): rejected as a duplicate.
    ex3 = _upload(creator2, "sample_3_resent.pdf").json()
    r = creator2.post("/api/pos", json={**ex3["fields"], "items": ex3["line_items"],
                                        "upload_token": ex3["upload_token"]})
    assert r.status_code == 409 and "already exists" in r.json()["detail"]


def test_upload_token_bound_to_user(creator1, creator2):
    ex = _upload(creator1, "sample_1_digital.pdf").json()
    r = creator2.post("/api/pos", json={**ex["fields"], "items": ex["line_items"],
                                        "upload_token": ex["upload_token"]})
    assert r.status_code == 403
    r = creator2.post("/api/pos", json={**ex["fields"], "items": ex["line_items"],
                                        "upload_token": ex["upload_token"] + "x"})
    assert r.status_code == 400


def test_sample_2_saved_as_draft_but_cannot_submit(creator1):
    ex = _upload(creator1, "sample_2_mismatch.pdf").json()
    po = creator1.post("/api/pos", json={**ex["fields"], "items": ex["line_items"],
                                         "upload_token": ex["upload_token"]}).json()
    r = creator1.post(f"/api/pos/{po['id']}/submit")
    assert r.status_code == 422 and "1,42,500.00" in r.json()["detail"]


def test_garbled_upload_offers_manual_entry_page(creator1):
    r = creator1.post("/pos/upload", files={"pdf": ("sample_4_garbled.pdf",
                                                    _read("sample_4_garbled.pdf"), "application/pdf")})
    assert r.status_code == 200
    assert "automatic extraction failed" in r.text and "garbled" in r.text
    assert 'name="po_number" value=""' in r.text  # nothing fabricated


def test_upload_page_prefills_and_flags_mismatch(creator1):
    r = creator1.post("/pos/upload", files={"pdf": ("s2.pdf", _read("sample_2_mismatch.pdf"),
                                                    "application/pdf")})
    assert r.status_code == 200
    assert 'value="PO-2026-003"' in r.text and "XYZ Cosmetics LLP" in r.text
    assert "₹1,24,500.00 but the PO total is ₹1,42,500.00" in r.text


@pytest.mark.parametrize("payload,status", [
    (b"not a pdf at all", 400),
    (b"%PDF-1.4\n" + b"0" * (5 * 1024 * 1024), 413),
    (b"%PDF-1.4 broken", 400),
])
def test_bad_uploads_rejected(creator1, payload, status):
    r = creator1.post("/api/pos/extract", files={"file": ("x.pdf", payload, "application/pdf")})
    assert r.status_code == status


def test_approver_only_cannot_upload(approver1):
    assert _upload(approver1, "sample_1_digital.pdf").status_code == 403
