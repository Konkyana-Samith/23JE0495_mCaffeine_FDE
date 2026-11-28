"""Tests run against a real PostgreSQL database (TEST_DATABASE_URL), never the
production one, with the in-memory storage double."""
import os

os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL",
                                            "postgresql://postgres@/po_test?host=/tmp")
os.environ["SESSION_SECRET"] = "test-secret-test-secret-test-secret-123456"
os.environ["STORAGE_BACKEND"] = "memory"
os.environ["APP_ENV"] = "test"

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.db import SessionLocal, engine  # noqa: E402
from app.init_db import init_schema  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import DEMO_USERS, seed_users  # noqa: E402

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
PASSWORDS = {u: p for u, p, _, _ in DEMO_USERS}


@pytest.fixture(scope="session", autouse=True)
def _schema():
    init_schema(engine)
    with engine.begin() as c:
        c.execute(text("TRUNCATE users, user_roles RESTART IDENTITY CASCADE"))
    db = SessionLocal()
    seed_users(db)
    db.close()


@pytest.fixture(autouse=True)
def _clean():
    # TRUNCATE does not fire the row-level append-only trigger.
    with engine.begin() as c:
        c.execute(text("TRUNCATE po_actions, po_line_items, purchase_orders RESTART IDENTITY CASCADE"))
    yield


def login(username: str) -> TestClient:
    c = TestClient(app)
    r = c.post("/api/login", json={"username": username, "password": PASSWORDS[username]})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture
def creator1():
    return login("creator1")


@pytest.fixture
def creator2():
    return login("creator2")


@pytest.fixture
def approver1():
    return login("approver1")


@pytest.fixture
def lead1():
    return login("lead1")


@pytest.fixture
def anon():
    return TestClient(app)


def good_po(number="PO-T-001", **over):
    po = {
        "po_number": number, "po_date": "15-11-2026", "vendor_name": "ABC Industries",
        "document_total": "₹1,24,500.00",
        "items": [
            {"sku": "MC-001", "description": "Body Wash 200ml", "quantity": "500",
             "unit_price": "₹120.00", "line_total": "₹60,000.00"},
            {"sku": "MC-014", "description": "Coffee Face Scrub 100g", "quantity": "300",
             "unit_price": "Rs. 95", "line_total": "INR 28,500"},
            {"sku": "HY-203", "description": "Sunscreen SPF50 50ml", "quantity": "200",
             "unit_price": "180", "line_total": "36,000.00"},
        ],
    }
    po.update(over)
    return po


def create(client, **kw) -> dict:
    r = client.post("/api/pos", json=good_po(**kw))
    assert r.status_code == 201, r.text
    return r.json()


def submitted(client, **kw) -> dict:
    po = create(client, **kw)
    r = client.post(f"/api/pos/{po['id']}/submit")
    assert r.status_code == 200, r.text
    return r.json()
