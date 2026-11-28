from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    pass


def make_engine(url: str) -> Engine:
    return create_engine(
        url,
        pool_pre_ping=True,  # survive Neon/Supabase idle disconnects
        pool_size=5,
        max_overflow=5,
        pool_recycle=300,
        connect_args={
            "connect_timeout": 5,
            # Safe with PgBouncer/Supavisor transaction pooling.
            "prepare_threshold": None,
        },
    )


engine: Engine = make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_database(eng: Engine | None = None) -> None:
    """Raise if the database cannot answer a trivial query."""
    with (eng or engine).connect() as conn:
        conn.execute(text("SELECT 1"))
