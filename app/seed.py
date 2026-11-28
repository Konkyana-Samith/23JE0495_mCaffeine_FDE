"""Idempotent seeding of the four demo users.

    python -m app.seed

Passwords are hashed with bcrypt before they are stored; re-running resets
them to the documented demo values and re-applies the roles.
These are DEMO credentials for evaluators and are intentionally documented
in the README. They are not secrets.
"""
import logging

from sqlalchemy import select

from app.core.db import SessionLocal
from app.core.log_config import setup_logging
from app.models import ROLE_APPROVER, ROLE_CREATOR, User, UserRole
from app.core.security import hash_password, verify_password

log = logging.getLogger("app.seed")

DEMO_USERS = [
    # username,   password,            full name,          roles
    ("creator1", "Creator1@PEP2026", "Asha Creator", [ROLE_CREATOR]),
    ("creator2", "Creator2@PEP2026", "Ravi Creator", [ROLE_CREATOR]),
    ("approver1", "Approver1@PEP2026", "Meera Finance", [ROLE_APPROVER]),
    ("lead1", "Lead1@PEP2026", "Karan Lead", [ROLE_CREATOR, ROLE_APPROVER]),
]


def seed_users(db=None) -> None:
    own = db is None
    db = db or SessionLocal()
    try:
        for username, password, full_name, roles in DEMO_USERS:
            user = db.execute(select(User).where(User.username == username)).scalar_one_or_none()
            if user is None:
                user = User(username=username, full_name=full_name, password_hash=hash_password(password))
                db.add(user)
                log.info("Created user %s", username)
            else:
                user.full_name = full_name
                if not verify_password(password, user.password_hash):
                    user.password_hash = hash_password(password)
            user.roles = [r for r in user.roles if r.role in roles] + [
                UserRole(role=r) for r in roles if r not in user.role_names]
        db.commit()
        log.info("Seeded %d demo users", len(DEMO_USERS))
    finally:
        if own:
            db.close()


if __name__ == "__main__":
    setup_logging()
    seed_users()
