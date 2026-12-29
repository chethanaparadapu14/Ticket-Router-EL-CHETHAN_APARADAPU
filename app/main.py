import os
import hmac
import json
import time
import secrets
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
from contextlib import asynccontextmanager
from threading import Lock
from fastapi import FastAPI, Depends, HTTPException, Query, Request, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from app.database import get_connection, init_db, import_legacy_tickets
from app.auth import (QUEUES, email_address, add_user, bootstrap_manager, password_hash,
                      password_matches, issue_session, token_hash, current_user, require_manager, bearer)

# Lazy import keeps account/database testing independent from model binaries.
def TicketPredictor():
    from app.predictor import TicketPredictor as Predictor
    return Predictor()


@asynccontextmanager
async def lifespan(app):
    init_db()
    bootstrap_manager()
    app.state.predictor = TicketPredictor()
    yield


app = FastAPI(title="TicketRouter API", description="AI-powered support ticket management",
              version="2.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[x.strip() for x in os.getenv(
    "TICKETROUTER_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")],
    allow_credentials=False, allow_methods=["GET", "POST", "PATCH", "OPTIONS"], allow_headers=["*"])

STATUSES = ("Open", "In Progress", "Pending", "Resolved", "Closed")
PRIORITIES = ("Low", "Medium", "High", "Urgent")
login_attempts = {}
attempt_lock = Lock()
DUMMY_HASH = password_hash("not-a-valid-account-password")


def rate_limit(request, key):
    # Small, bounded per-instance throttle; replace with shared rate limiting if scaled.
    identity = (key, request.client.host if request.client else "unknown")
    now = time.monotonic()
    with attempt_lock:
        if len(login_attempts) >= 4096:
            for k, v in list(login_attempts.items()):
                if now - v[0] >= 60:
                    del login_attempts[k]
            if len(login_attempts) >= 4096 and identity not in login_attempts:
                raise HTTPException(429, "Too many attempts; try again later")
        start, count = login_attempts.get(identity, (now, 0))
        if now - start >= 60:
            start, count = now, 0
        if count >= 15:
            raise HTTPException(429, "Too many attempts; try again in a minute")
        login_attempts[identity] = (start, count + 1)


class Login(BaseModel):
    email: str = Field(min_length=5, max_length=200)
    password: str = Field(min_length=1, max_length=128)


class GoogleCredential(BaseModel):
    credential: str = Field(min_length=1, max_length=10000)


class Registration(Login):
    name: str = Field(min_length=2, max_length=100)
    password: str = Field(min_length=12, max_length=128)


class AgentRegistration(Registration):
    queue: str


class ChangePassword(BaseModel):
    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


@app.get("/health")
def health():
    return {"status": "healthy", "service": "TicketRouter", "api_version": 2,
            "model_loaded": hasattr(app.state, "predictor"),
            "storage": "postgresql" if os.getenv("DATABASE_URL") else "sqlite"}


class LegacyTicket(BaseModel):
    id: int = Field(gt=0)
    ticket_number: str = Field(min_length=5,max_length=32)
    subject: str = Field(min_length=1,max_length=200)
    description: str = Field(min_length=1,max_length=10000)
    customer_name: str = Field(min_length=1,max_length=200)
    customer_email: str = Field(min_length=1,max_length=200)
    priority: str
    status: str
    predicted_queue: str | None = None
    confidence: float | None = None
    top_predictions: list[dict] = Field(default_factory=list,max_length=20)
    assigned_queue: str | None = None
    assigned_agent: str | None = None
    needs_review: bool = False
    model_version: str | None = None
    inference_latency_ms: float | None = None
    created_at: str
    updated_at: str
    resolved_at: str | None = None


class LegacyImport(BaseModel):
    tickets: list[LegacyTicket] = Field(min_length=1,max_length=200)


@app.post("/api/admin/legacy-import")
def migrate_legacy(body: LegacyImport, request: Request,
                   x_migration_token: str | None = Header(default=None)):
    # Enabled only by an owner-set one-time secret. No customer information
    # is saved in environment variables or included in the response.
    expected = os.getenv("TICKETROUTER_LEGACY_IMPORT_TOKEN")
    if not expected or len(expected) < 24:
        raise HTTPException(404, "Not found")
    rate_limit(request, "legacy-import")
    if not x_migration_token or not hmac.compare_digest(expected, x_migration_token):
        raise HTTPException(403, "Invalid migration credential")
    for row in body.tickets:
        if row.priority not in PRIORITIES or row.status not in STATUSES or row.ticket_number != f"TKT-{row.id:06d}":
            raise HTTPException(400, "Invalid legacy ticket metadata")
    count = import_legacy_tickets([r.model_dump() for r in body.tickets])
    return {"imported": count, "complete": True}


@app.post("/api/auth/register", status_code=201)
def register(body: Registration, request: Request):
    rate_limit(request, "register")
    with get_connection() as db:
        user = add_user(db, body.name, email_address(body.email), body.password, "customer")
        return issue_session(db, user)


@app.post("/api/auth/login")
def login(body: Login, request: Request):
    rate_limit(request, "login")
    with get_connection() as db:
        user = db.execute("SELECT * FROM users WHERE email=?", (email_address(body.email),)).fetchone()
        valid = password_matches(body.password, user["password_hash"] if user else DUMMY_HASH)
        if not user or not valid:
            raise HTTPException(401, "Incorrect email or password")
        return issue_session(db, user)


def google_client_id():
    return os.getenv("TICKETROUTER_GOOGLE_CLIENT_ID", "").strip()


def require_google():
    client_id = google_client_id()
    if not client_id:
        raise HTTPException(503, "Google sign-in is not configured")
    return client_id


def verify_google_credential(credential, client_id):
    # Verify Google's signature, issuer, expiration, and our exact audience.
    from google.oauth2 import id_token
    from google.auth.transport import requests
    from google.auth.exceptions import GoogleAuthError
    try:
        return id_token.verify_oauth2_token(credential, requests.Request(), client_id)
    except ValueError:
        raise HTTPException(401, "Invalid or expired Google credential")
    except GoogleAuthError:
        raise HTTPException(503, "Google verification temporarily unavailable")


def verified_google_claims(body, request):
    client_id = require_google()
    rate_limit(request, "google-login")
    claims = verify_google_credential(body.credential, client_id)
    subject, email, nonce = claims.get("sub"), claims.get("email"), claims.get("nonce")
    if not isinstance(subject, str) or not subject or len(subject) > 255 or not isinstance(email, str) or len(email) > 200 or claims.get("email_verified") is not True or not isinstance(nonce, str) or not nonce:
        raise HTTPException(401, "Google identity or verified email is missing")
    # Consume the nonce in a separate committed transaction; replay is rejected
    # even when the later account operation fails.
    with get_connection() as db:
        used = db.execute("DELETE FROM google_challenges WHERE nonce_hash=? AND expires_at>? RETURNING nonce_hash",
                          (token_hash(nonce), int(time.time()))).fetchone()
        if not used:
            raise HTTPException(401, "Google sign-in expired; reload and try again")
    return subject, email_address(email), str(claims.get("name") or email)[:100]


@app.get("/api/auth/google/config")
def google_config():
    return {"enabled": bool(google_client_id())}


@app.post("/api/auth/google/challenge")
def google_challenge(request: Request):
    client_id = require_google()
    rate_limit(request, "google-challenge")
    nonce = secrets.token_urlsafe(32)
    now = int(time.time())
    with get_connection() as db:
        db.execute("DELETE FROM google_challenges WHERE expires_at<=?", (now,))
        db.execute("INSERT INTO google_challenges(nonce_hash,expires_at) VALUES (?,?)", (token_hash(nonce), now+600))
    return {"client_id": client_id, "nonce": nonce}


@app.post("/api/auth/google/login")
def google_login(body: GoogleCredential, request: Request):
    subject, email, name = verified_google_claims(body, request)
    with get_connection() as db:
        user = db.execute("SELECT u.* FROM users u JOIN google_identities g ON g.user_id=u.id WHERE g.subject=?", (subject,)).fetchone()
        if user:
            if user["role"] != "customer":
                raise HTTPException(403, "Staff accounts must sign in with their assigned credentials")
            return issue_session(db, user)
        # Never use email alone to attach an identity to an existing account.
        if db.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone():
            raise HTTPException(409, "Account already exists. Sign in with your password and link Google in Account settings if you are a customer.")
        user = add_user(db, name, email, secrets.token_urlsafe(48), "customer")
        linked = db.execute("INSERT INTO google_identities(subject,user_id,google_only) VALUES (?,?,1) ON CONFLICT DO NOTHING RETURNING subject",
                            (subject,user["id"])).fetchone()
        if not linked:
            raise HTTPException(409, "Google account is already linked; try again")
        return issue_session(db, user)


@app.get("/api/auth/google/status")
def google_status(user=Depends(current_user)):
    with get_connection() as db:
        identity = db.execute("SELECT google_only FROM google_identities WHERE user_id=?", (user["id"],)).fetchone()
    return {"enabled": bool(google_client_id()) and user["role"]=="customer",
            "linked": bool(identity), "google_only": bool(identity and identity["google_only"])}


@app.post("/api/auth/google/link")
def google_link(body: GoogleCredential, request: Request, user=Depends(current_user)):
    if user["role"] != "customer":
        raise HTTPException(403, "Google linking is available only for customers")
    subject, email, _ = verified_google_claims(body, request)
    if email != user["email"]:
        raise HTTPException(403, "Use the Google account with the same email address")
    with get_connection() as db:
        existing = db.execute("SELECT subject FROM google_identities WHERE user_id=?", (user["id"],)).fetchone()
        if existing and existing["subject"] == subject:
            return {"linked": True}
        linked = db.execute("INSERT INTO google_identities(subject,user_id,google_only) VALUES (?,?,0) ON CONFLICT DO NOTHING RETURNING subject",
                            (subject,user["id"])).fetchone()
        if not linked:
            raise HTTPException(409, "This Google identity or customer account is already linked")
    return {"linked": True}


@app.get("/api/auth/me")
def me(user=Depends(current_user)):
    return user


@app.post("/api/auth/logout")
def logout(user=Depends(current_user), credentials=Depends(bearer)):
    with get_connection() as db:
        db.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(credentials.credentials),))
    return {"ok": True}


@app.post("/api/auth/password")
def change_password(body: ChangePassword, user=Depends(current_user)):
    with get_connection() as db:
        row = db.execute("SELECT password_hash FROM users WHERE id=?", (user["id"],)).fetchone()
        if not password_matches(body.old_password, row["password_hash"]):
            raise HTTPException(400, "Current password is incorrect")
        db.execute("UPDATE users SET password_hash=? WHERE id=?", (password_hash(body.new_password),user["id"]))
        db.execute("DELETE FROM sessions WHERE user_id=?", (user["id"],))
    return {"ok": True}


class TicketCreate(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=5, max_length=10000)
    priority: str = "Medium"


def scope(user, mine=False, deleted=False):
    if deleted and user["role"] != "manager":
        raise HTTPException(403, "Only managers can view deleted tickets")
    visibility = "deleted_at IS NOT NULL" if deleted else "deleted_at IS NULL"
    if user["role"] == "manager":
        return visibility, []
    if user["role"] == "customer":
        return visibility + " AND customer_id=?", [user["id"]]
    if mine:
        return visibility + " AND agent_id=?", [user["id"]]
    return visibility + " AND (agent_id=? OR (agent_id IS NULL AND assigned_queue=? AND needs_review=0))", [user["id"],user["queue"]]


def ticket_dict(row):
    item = dict(row)
    item["top_predictions"] = json.loads(item.get("top_predictions") or "[]")
    item["needs_review"] = bool(item["needs_review"])
    return item


def retrieve(db, ticket_id, user, include_deleted=False):
    where, args = ("1=1", []) if include_deleted and user["role"] == "manager" else scope(user)
    row = db.execute(f"SELECT * FROM tickets WHERE id=? AND {where}", [ticket_id,*args]).fetchone()
    if not row:
        raise HTTPException(404, "Ticket not found")
    return row


def event(db, ticket_id, actor, kind, detail):
    db.execute("INSERT INTO ticket_events(ticket_id,actor_id,event,detail) VALUES (?,?,?,?)",
               (ticket_id,actor["id"],kind,detail))


def threshold(db):
    return float(db.execute("SELECT value FROM settings WHERE key='confidence_threshold'").fetchone()["value"])


@app.post("/api/tickets", status_code=201)
def create_ticket(ticket: TicketCreate, user=Depends(current_user)):
    if user["role"] != "customer":
        raise HTTPException(403, "Only customers can submit tickets")
    if ticket.priority not in PRIORITIES:
        raise HTTPException(400, "Invalid priority")
    if len(ticket.subject.strip()) < 3 or len(ticket.description.strip()) < 5:
        raise HTTPException(400, "Subject and description cannot be blank")
    prediction = app.state.predictor.predict(ticket.subject + " " + ticket.description)
    with get_connection() as db:
        needs_review = prediction["confidence"] < threshold(db) or prediction["predicted_queue"] not in QUEUES
        assigned_queue = "Manual Review" if needs_review else prediction["predicted_queue"]
        row = db.execute("""INSERT INTO tickets(subject,description,customer_name,customer_email,
            priority,predicted_queue,confidence,top_predictions,assigned_queue,needs_review,model_version,
            inference_latency_ms,customer_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id""",
            (ticket.subject.strip(),ticket.description.strip(),user["name"],user["email"],ticket.priority,
             prediction["predicted_queue"],prediction["confidence"],json.dumps(prediction["top_predictions"]),
             assigned_queue,int(needs_review),prediction["model_version"],prediction["inference_latency_ms"],user["id"])).fetchone()
        ticket_id = row["id"]
        db.execute("UPDATE tickets SET ticket_number=? WHERE id=?", (f"TKT-{ticket_id:06d}",ticket_id))
        event(db,ticket_id,user,"created",f"Ticket opened and routed to {assigned_queue}")
        return ticket_dict(retrieve(db,ticket_id,user))


@app.get("/api/tickets")
def list_tickets(status: str | None = None, queue: str | None = None,
                 search: str | None = Query(default=None,max_length=200), mine: bool = False,
                 limit: int = Query(default=50,ge=1,le=200), offset: int = Query(default=0,ge=0), deleted: bool = False,
                 user=Depends(current_user)):
    where, args = scope(user,mine,deleted)
    if status:
        where += " AND status=?"; args.append(status)
    if queue:
        where += " AND assigned_queue=?"; args.append(queue)
    if search:
        where += " AND (LOWER(ticket_number) LIKE ? OR LOWER(subject) LIKE ?)"
        term = "%" + search.lower() + "%"
        args.extend([term,term])
    with get_connection() as db:
        total = db.execute(f"SELECT COUNT(*) AS n FROM tickets WHERE {where}",args).fetchone()["n"]
        rows = db.execute(f"SELECT * FROM tickets WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",[*args,limit,offset]).fetchall()
    return {"count":total,"tickets":[ticket_dict(r) for r in rows]}


@app.get("/api/tickets/{ticket_id}")
def get_ticket(ticket_id: int,user=Depends(current_user)):
    with get_connection() as db:
        return ticket_dict(retrieve(db,ticket_id,user,include_deleted=True))


@app.get("/api/tickets/{ticket_id}/history")
def history(ticket_id: int,user=Depends(current_user)):
    with get_connection() as db:
        retrieve(db,ticket_id,user,include_deleted=True)
        rows = db.execute("""SELECT e.id,e.event,e.detail,e.created_at,u.name AS actor
                             FROM ticket_events e JOIN users u ON u.id=e.actor_id
                             WHERE e.ticket_id=? ORDER BY e.id DESC""",(ticket_id,)).fetchall()
    return {"events":[dict(r) for r in rows]}


class TicketUpdate(BaseModel):
    status: str | None = None
    priority: str | None = None
    assigned_queue: str | None = None
    agent_id: int | None = None
    unassign: bool = False
    claim: bool = False


@app.patch("/api/tickets/{ticket_id}")
def update_ticket(ticket_id: int, body: TicketUpdate, user=Depends(current_user)):
    if user["role"] == "customer":
        raise HTTPException(403,"Customers cannot modify routing or status")
    if body.status is not None and body.status not in STATUSES:
        raise HTTPException(400,"Invalid status")
    if body.priority is not None and body.priority not in PRIORITIES:
        raise HTTPException(400,"Invalid priority")
    with get_connection() as db:
        row = retrieve(db,ticket_id,user)
        if db.postgres:
            # Lock the row, then re-check scope before allowing concurrent updates.
            db.execute("SELECT id FROM tickets WHERE id=? FOR UPDATE",(ticket_id,))
            row = retrieve(db,ticket_id,user)
        changes = {}
        if user["role"] == "agent":
            if body.priority is not None or body.assigned_queue is not None or body.agent_id is not None or body.unassign:
                raise HTTPException(403,"Only managers can change assignment and priority")
            if body.claim:
                if row["status"] in ("Resolved","Closed"):
                    raise HTTPException(409,"Resolved or closed tickets cannot be claimed")
                if row["agent_id"] is not None and row["agent_id"] != user["id"]:
                    raise HTTPException(409,"Ticket already assigned")
                cursor = db.execute("""UPDATE tickets SET agent_id=?,assigned_agent=?,updated_at=CURRENT_TIMESTAMP
                                       WHERE id=? AND deleted_at IS NULL AND agent_id IS NULL AND assigned_queue=? AND needs_review=0""",
                                    (user["id"],user["name"],ticket_id,user["queue"]))
                if cursor.rowcount != 1:
                    raise HTTPException(409,"Ticket already assigned or moved")
                event(db,ticket_id,user,"claimed","Ticket claimed by agent")
                row = retrieve(db,ticket_id,user)
            if body.status is not None and row["agent_id"] != user["id"]:
                raise HTTPException(403,"Claim this ticket before updating status")
        else:
            if body.claim:
                raise HTTPException(400,"Use agent assignment instead")
            if body.priority is not None:
                changes["priority"] = body.priority
            if body.assigned_queue is not None:
                if body.assigned_queue not in (*QUEUES,"Manual Review"):
                    raise HTTPException(400,"Invalid support queue")
                changes.update(assigned_queue=body.assigned_queue,needs_review=int(body.assigned_queue=="Manual Review"))
                if body.assigned_queue != row["assigned_queue"]:
                    changes.update(agent_id=None,assigned_agent=None)
            if body.unassign and body.agent_id is not None:
                raise HTTPException(400,"Choose assignment or unassignment")
            if body.unassign:
                changes.update(agent_id=None,assigned_agent=None)
            if body.agent_id is not None:
                agent = db.execute("SELECT * FROM users WHERE id=? AND role='agent'",(body.agent_id,)).fetchone()
                if not agent or agent["queue"] != changes.get("assigned_queue",row["assigned_queue"]):
                    raise HTTPException(400,"Agent must belong to the assigned support queue")
                changes.update(agent_id=agent["id"],assigned_agent=agent["name"])
        if body.status is not None:
            changes["status"] = body.status
            changes["resolved_at"] = (row["resolved_at"] or datetime.now(timezone.utc).isoformat()) if body.status in ("Resolved","Closed") else None
        if changes:
            fields = ", ".join(f"{k}=?" for k in changes)
            args = [*changes.values(),ticket_id]
            condition = "id=? AND deleted_at IS NULL"
            if user["role"] == "agent":
                condition += " AND agent_id=?"; args.append(user["id"])
            updated = db.execute(f"UPDATE tickets SET {fields},updated_at=CURRENT_TIMESTAMP WHERE {condition}",args)
            if updated.rowcount != 1:
                raise HTTPException(409,"Ticket assignment changed; refresh")
            detail = ", ".join(f"{k}: {v}" for k,v in changes.items() if k in ("status","priority","assigned_queue","assigned_agent"))
            event(db,ticket_id,user,"updated",detail or "Assignment updated")
        elif not body.claim:
            raise HTTPException(400,"No updates provided")
        return ticket_dict(retrieve(db,ticket_id,user))


@app.post("/api/tickets/{ticket_id}/delete")
def soft_delete_ticket(ticket_id: int, user=Depends(require_manager)):
    with get_connection() as db:
        changed = db.execute(
            """UPDATE tickets SET deleted_at=CURRENT_TIMESTAMP, deleted_by=?, updated_at=CURRENT_TIMESTAMP
               WHERE id=? AND deleted_at IS NULL RETURNING id""", (user["id"],ticket_id)).fetchone()
        if changed is None:
            raise HTTPException(404,"Active ticket not found")
        event(db,ticket_id,user,"deleted","Ticket moved to deleted tickets")
        return ticket_dict(retrieve(db,ticket_id,user,include_deleted=True))


@app.post("/api/tickets/{ticket_id}/restore")
def restore_ticket(ticket_id: int, user=Depends(require_manager)):
    with get_connection() as db:
        changed = db.execute(
            """UPDATE tickets SET deleted_at=NULL, deleted_by=NULL, updated_at=CURRENT_TIMESTAMP
               WHERE id=? AND deleted_at IS NOT NULL RETURNING id""", (ticket_id,)).fetchone()
        if changed is None:
            raise HTTPException(404,"Deleted ticket not found")
        event(db,ticket_id,user,"restored","Ticket restored")
        return ticket_dict(retrieve(db,ticket_id,user))


class PermanentDeletion(BaseModel):
    confirm_ticket_number: str = Field(min_length=5,max_length=32)


@app.post("/api/tickets/{ticket_id}/purge")
def purge_ticket(ticket_id: int, body: PermanentDeletion, user=Depends(require_manager)):
    # Acquire a writer lock on the exact archived ticket. This prevents a
    # concurrent restore or purge before its events and row are removed.
    with get_connection() as db:
        locked = db.execute(
            """UPDATE tickets SET deleted_at=deleted_at
               WHERE id=? AND deleted_at IS NOT NULL AND ticket_number=?
               RETURNING id""", (ticket_id,body.confirm_ticket_number)).fetchone()
        if locked is None:
            raise HTTPException(409,"Ticket must be deleted first and confirmation must match its ticket number")
        db.execute("DELETE FROM ticket_events WHERE ticket_id=?", (ticket_id,))
        removed = db.execute("DELETE FROM tickets WHERE id=? AND deleted_at IS NOT NULL RETURNING id",
                             (ticket_id,)).fetchone()
        if removed is None:
            raise HTTPException(409,"Ticket changed; refresh and try again")
    return {"purged": True, "ticket_number": body.confirm_ticket_number}


def scoped_rows(user, mine=False):
    where,args = scope(user,mine)
    with get_connection() as db:
        return [dict(r) for r in db.execute(f"SELECT * FROM tickets WHERE {where}",args)]


def parse_time(value):
    dt = datetime.fromisoformat(str(value).replace("Z","+00:00"))
    return dt.replace(tzinfo=dt.tzinfo or timezone.utc)


@app.get("/api/reports/summary")
def report_summary(mine: bool = False,user=Depends(current_user)):
    rows = scoped_rows(user,mine)
    statuses = Counter(r["status"] for r in rows)
    summary = {key:statuses[status] for key,status in [("open_tickets","Open"),("in_progress","In Progress"),
        ("pending","Pending"),("resolved","Resolved"),("closed","Closed")]}
    summary.update(total_tickets=len(rows),needs_review=sum(r["needs_review"] for r in rows))
    times = [(parse_time(r["resolved_at"])-parse_time(r["created_at"])).total_seconds()/3600
             for r in rows if r["resolved_at"]]
    today = datetime.now(timezone.utc).date()
    daily = Counter(parse_time(r["created_at"]).date() for r in rows)
    return {"summary":summary,"average_resolution_hours":round(sum(times)/len(times),2) if times else None,
            "daily_volume":[{"date":str(day),"ticket_count":daily[day]} for day in
                            [today-timedelta(days=i) for i in range(6,-1,-1)]]}


@app.get("/api/reports/queues")
def report_queues(user=Depends(current_user)):
    groups = defaultdict(list)
    for row in scoped_rows(user):
        groups[row["assigned_queue"] or "Unassigned"].append(row)
    rows=[]
    for queue,items in sorted(groups.items(),key=lambda pair:-len(pair[1])):
        counts=Counter(x["status"] for x in items)
        conf=[x["confidence"] for x in items if x["confidence"] is not None]
        rows.append({"queue":queue,"total_tickets":len(items),"open_tickets":counts["Open"],
                     "in_progress":counts["In Progress"],"resolved":counts["Resolved"],
                     "average_ai_confidence":round(sum(conf)/len(conf),4) if conf else None})
    return {"queue_count":len(rows),"queues":rows}


@app.get("/api/agents")
def agents(user=Depends(require_manager)):
    with get_connection() as db:
        rows=db.execute("SELECT id,name,email,queue FROM users WHERE role='agent' ORDER BY name").fetchall()
    return {"agents":[dict(r) for r in rows]}


@app.post("/api/agents", status_code=201)
def create_agent(body:AgentRegistration,user=Depends(require_manager)):
    if body.queue not in QUEUES:
        raise HTTPException(400,"Invalid support queue")
    with get_connection() as db:
        return add_user(db,body.name,email_address(body.email),body.password,"agent",body.queue)


@app.get("/api/reports/team")
def team(user=Depends(require_manager)):
    staff=agents(user)["agents"]
    rows=scoped_rows(user)
    for agent in staff:
        assigned=[r for r in rows if r["agent_id"]==agent["id"]]
        agent.update(total=len(assigned),active=sum(r["status"] not in ("Resolved","Closed") for r in assigned),
                     resolved=sum(r["status"] in ("Resolved","Closed") for r in assigned))
    return {"agents":staff}


@app.get("/api/settings")
def settings(user=Depends(require_manager)):
    with get_connection() as db:
        return {"confidence_threshold":threshold(db),"queues":QUEUES}


class SettingsUpdate(BaseModel):
    confidence_threshold: float=Field(ge=0.0,le=1.0)


@app.patch("/api/settings")
def update_settings(body:SettingsUpdate,user=Depends(require_manager)):
    with get_connection() as db:
        db.execute("UPDATE settings SET value=? WHERE key='confidence_threshold'",(str(body.confidence_threshold),))
    return {"confidence_threshold":body.confidence_threshold,"queues":QUEUES}

@app.get("/api/notifications")
def notifications(user=Depends(current_user)):
    # Scope is enforced before returning activity; no events from unrelated customers.
    where, args = scope(user, mine=user["role"] == "agent")
    with get_connection() as db:
        rows = db.execute(f"""SELECT e.id,e.event,e.detail,e.created_at,t.ticket_number
             FROM ticket_events e JOIN tickets t ON t.id=e.ticket_id
             WHERE t.id IN (SELECT id FROM tickets WHERE {where})
             ORDER BY e.id DESC LIMIT 20""",args).fetchall()
    return {"notifications":[dict(r) for r in rows]}
