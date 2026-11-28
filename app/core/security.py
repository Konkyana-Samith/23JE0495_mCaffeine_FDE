"""Password hashing (bcrypt) and the current-user lookup from the signed session."""
import bcrypt
from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.errors import AppError, LoginRequired
from app.models import User

_DUMMY_HASH = bcrypt.hashpw(b"timing-equaliser", bcrypt.gensalt(rounds=12)).decode()


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def authenticate(db: Session, username: str, password: str) -> User | None:
    user = db.query(User).filter(User.username == (username or "").strip().lower()).one_or_none()
    if user is None:
        verify_password(password or "", _DUMMY_HASH)  # same cost whether or not the user exists
        return None
    return user if verify_password(password or "", user.password_hash) else None


def _session_user(request: Request, db: Session) -> User | None:
    uid = request.session.get("uid")
    if not isinstance(uid, int):
        return None
    return db.get(User, uid)


def api_user(request: Request, db: Session = Depends(get_db)) -> User:
    """JSON API: no valid session -> 401."""
    user = _session_user(request, db)
    if user is None:
        raise AppError(401, "Authentication required.")
    return user


def web_user(request: Request, db: Session = Depends(get_db)) -> User:
    """HTML pages: no valid session -> redirect to /login."""
    user = _session_user(request, db)
    if user is None:
        raise LoginRequired(request.url.path)
    return user
