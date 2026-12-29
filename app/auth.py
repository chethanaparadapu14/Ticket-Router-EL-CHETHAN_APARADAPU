"""Account credentials and revocable, expiring opaque bearer sessions."""
import hashlib
import hmac
import os
import re
import secrets
import time
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from app.database import get_connection

ROUNDS = 600_000
SESSION_SECONDS = 12 * 3600
bearer = HTTPBearer(auto_error=False)
QUEUES = ("Technical Support", "Product Support", "Customer Service", "IT Support",
          "Billing and Payments", "Returns and Exchanges")


def email_address(value):
    value = value.strip().lower()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
        raise HTTPException(400, "Enter a valid email address")
    return value


def password_hash(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ROUNDS)
    return f"{salt}:{digest.hex()}"


def password_matches(password, stored):
    salt, expected = stored.split(":", 1)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ROUNDS)
    return hmac.compare_digest(digest.hex(), expected)


def public_user(row):
    return {k: row[k] for k in ("id", "email", "name", "role", "queue")}


def add_user(db, name, email, password, role, queue=None):
    if not name.strip():
        raise HTTPException(400, "Name is required")
    row = db.execute("""INSERT INTO users(name,email,password_hash,role,queue)
            VALUES (?,?,?,?,?) ON CONFLICT(email) DO NOTHING RETURNING id""",
            (name.strip(), email, password_hash(password), role, queue)).fetchone()
    if row is None:
        raise HTTPException(409, "An account already exists")
    return public_user(db.execute("SELECT * FROM users WHERE id=?", (row["id"],)).fetchone())


def bootstrap_manager():
    email = os.getenv("TICKETROUTER_ADMIN_EMAIL")
    password = os.getenv("TICKETROUTER_ADMIN_PASSWORD")
    reset_id = os.getenv("TICKETROUTER_ADMIN_RESET_ID", "").strip()
    if not email and not password and not reset_id:
        return
    if not email or not password or len(password) < 12:
        raise RuntimeError("Set admin email and a strong password (12+ characters)")
    email = email_address(email)
    with get_connection() as db:
        row = db.execute("SELECT id, role FROM users WHERE email=?", (email,)).fetchone()
        if row:
            if row["role"] != "manager":
                raise RuntimeError("The bootstrap manager email belongs to another role")
            if reset_id:
                # A deployment operator may request a one-time reset. A durable
                # marker makes restarts safe and the transaction revokes old sessions.
                marker_key = "manager_reset:" + hashlib.sha256(
                    (email + ":" + reset_id).encode()).hexdigest()
                marker = db.execute(
                    "INSERT INTO settings(key,value) VALUES (?,?) "
                    "ON CONFLICT(key) DO NOTHING RETURNING key",
                    (marker_key, "complete")).fetchone()
                if marker:
                    db.execute("UPDATE users SET password_hash=? WHERE id=?",
                               (password_hash(password), row["id"]))
                    db.execute("DELETE FROM sessions WHERE user_id=?", (row["id"],))
                    print("Manager password recovery applied; previous manager sessions revoked.", flush=True)
        else:
            add_user(db, os.getenv("TICKETROUTER_ADMIN_NAME", "Support Manager"),
                     email, password, "manager")


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def issue_session(db, user):
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM sessions WHERE expires_at < ?", (int(time.time()),))
    db.execute("INSERT INTO sessions(token_hash,user_id,expires_at) VALUES (?,?,?)",
               (token_hash(token), user["id"], int(time.time()) + SESSION_SECONDS))
    return {"token": token, "user": public_user(user), "expires_in": SESSION_SECONDS}


def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if credentials is None:
        raise HTTPException(401, "Sign in required", headers={"WWW-Authenticate": "Bearer"})
    with get_connection() as db:
        row = db.execute("""SELECT u.* FROM users u JOIN sessions s ON u.id=s.user_id
                            WHERE s.token_hash=? AND s.expires_at>?""",
                         (token_hash(credentials.credentials), int(time.time()))).fetchone()
    if row is None:
        raise HTTPException(401, "Session expired or invalid", headers={"WWW-Authenticate": "Bearer"})
    return public_user(row)


def require_manager(user=Depends(current_user)):
    if user["role"] != "manager":
        raise HTTPException(403, "Manager access required")
    return user
