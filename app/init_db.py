import logging

from sqlalchemy import text

from app import models  # noqa: F401
from app.core.db import Base, engine
from app.core.log_config import setup_logging

log = logging.getLogger("app.init_db")

APPEND_ONLY_SQL = [
    """
    CREATE OR REPLACE FUNCTION po_actions_append_only() RETURNS trigger AS $$
    BEGIN
      RAISE EXCEPTION 'po_actions is append-only: % is not allowed', TG_OP;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_po_actions_append_only ON po_actions;",
    """
    CREATE TRIGGER trg_po_actions_append_only
      BEFORE UPDATE OR DELETE ON po_actions
      FOR EACH ROW EXECUTE FUNCTION po_actions_append_only();
    """,
    # RLS without policies blocks Supabase's public Data API; the app connects as table owner.
    "ALTER TABLE users ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE user_roles ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE purchase_orders ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE po_line_items ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE po_actions ENABLE ROW LEVEL SECURITY;",
]


def init_schema(eng=engine) -> None:
    Base.metadata.create_all(eng)
    with eng.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(424242)"))
        for stmt in APPEND_ONLY_SQL:
            conn.execute(text(stmt))
    log.info("Database schema ready")


def init_storage() -> None:
    from app.services.storage import storage
    try:
        storage.ensure_bucket()
        log.info("Object storage bucket ready")
    except Exception as e:
        log.error("Could not verify/create storage bucket: %s", e)


if __name__ == "__main__":
    setup_logging()
    init_schema()
    init_storage()
