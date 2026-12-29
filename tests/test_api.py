import pytest
from fastapi.testclient import TestClient
from app.main import app, login_attempts

PASSWORD = "unit-test-password-123"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("TICKETROUTER_ADMIN_RESET_ID", raising=False)
    monkeypatch.delenv("TICKETROUTER_GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.setenv("TICKETROUTER_DB", str(tmp_path / "tickets.db"))
    monkeypatch.setenv("TICKETROUTER_ADMIN_EMAIL", "manager@example.com")
    monkeypatch.setenv("TICKETROUTER_ADMIN_PASSWORD", PASSWORD)
    login_attempts.clear()

    class MockPredictor:
        def predict(self, text):
            return {
                "predicted_queue": "Technical Support",
                "confidence": 0.45 if "uncertain" in text else 0.92,
                "top_predictions": [{"queue":"Technical Support","confidence":0.92}],
                "model_version":"test-model-v1", "inference_latency_ms":5.0,
            }
    monkeypatch.setattr("app.main.TicketPredictor", MockPredictor)
    with TestClient(app) as test_client:
        yield test_client


def auth(data):
    return {"Authorization": "Bearer " + data["token"]}


def register(client, name="Customer A", email="a@example.com"):
    r=client.post("/api/auth/register",json={"name":name,"email":email,"password":PASSWORD,"role":"manager"})
    assert r.status_code==201,r.text
    assert r.json()["user"]["role"]=="customer"
    return auth(r.json())


def login(client,email):
    r=client.post("/api/auth/login",json={"email":email,"password":PASSWORD})
    assert r.status_code==200,r.text
    return auth(r.json())


def create_agent(client,manager,email="agent@example.com",queue="Technical Support"):
    r=client.post("/api/agents",headers=manager,json={"name":"Agent","email":email,"password":PASSWORD,"queue":queue})
    assert r.status_code==201,r.text
    return r.json(),login(client,email)


def ticket(client, headers, subject="Login issue", priority="High"):
    return client.post("/api/tickets",headers=headers,json={"subject":subject,"description":"Cannot access the account.",
        "priority":priority,"customer_name":"Spoofed name","customer_email":"spoofed@example.com"})


def test_health_and_no_anonymous_access(client):
    assert client.get("/health").json()["model_loaded"]
    assert client.get("/api/tickets").status_code==401
    assert client.get("/api/reports/summary").status_code==401
    assert ticket(client,{}).status_code==401


def test_register_login_and_logout(client):
    h=register(client)
    assert client.get("/api/auth/me",headers=h).json()["email"]=="a@example.com"
    assert client.post("/api/auth/login",json={"email":"a@example.com","password":"wrong"}).status_code==401
    assert client.post("/api/auth/logout",headers=h).status_code==200
    assert client.get("/api/auth/me",headers=h).status_code==401
    assert client.get("/api/auth/me",headers=login(client,"a@example.com")).status_code==200


def test_duplicate_registration(client):
    register(client)
    r=client.post("/api/auth/register",json={"name":"Duplicate","email":"A@example.com","password":PASSWORD})
    assert r.status_code==409


def test_ticket_routing_and_identity(client):
    customer=register(client)
    r=ticket(client,customer)
    assert r.status_code==201,r.text
    data=r.json()
    assert data["ticket_number"].startswith("TKT-")
    assert data["assigned_queue"]=="Technical Support"
    assert data["customer_email"]=="a@example.com"
    assert data["customer_name"]=="Customer A"
    assert not data["needs_review"]
    assert client.get("/api/tickets",headers=customer).json()["count"]==1
    assert client.get(f"/api/tickets/{data['id']}/history",headers=customer).json()["events"][0]["event"]=="created"


def test_customer_isolation(client):
    a=register(client)
    b=register(client,"Customer B","b@example.com")
    item=ticket(client,a).json()
    path=f"/api/tickets/{item['id']}"
    assert client.get(path,headers=b).status_code==404
    assert client.get(path+"/history",headers=b).status_code==404
    assert client.get("/api/tickets",headers=b).json()["count"]==0
    assert client.get("/api/reports/summary",headers=b).json()["summary"]["total_tickets"]==0
    assert client.patch(path,headers=a,json={"status":"Resolved"}).status_code==403
    assert client.get("/api/settings",headers=a).status_code==403
    assert client.post("/api/agents",headers=a,json={"name":"Fake","email":"evil@example.com","password":PASSWORD,"queue":"Technical Support"}).status_code==403


def test_invalid_input(client):
    h=register(client)
    assert ticket(client,h,priority="Critical").status_code==400
    assert ticket(client,h,subject="   ").status_code==400
    assert client.get("/api/tickets/999",headers=h).status_code==404


def test_agent_queue_and_claim(client):
    customer=register(client)
    manager=login(client,"manager@example.com")
    agent,h=create_agent(client,manager)
    _,other=create_agent(client,manager,"other@example.com","IT Support")
    item=ticket(client,customer).json()
    path=f"/api/tickets/{item['id']}"
    assert client.get(path,headers=other).status_code==404
    assert client.get("/api/tickets",headers=h,params={"mine":True}).json()["count"]==0
    assert client.get("/api/tickets",headers=h).json()["count"]==1
    assert client.patch(path,headers=h,json={"status":"Resolved"}).status_code==403
    r=client.patch(path,headers=h,json={"claim":True,"status":"In Progress"})
    assert r.status_code==200,r.text
    assert r.json()["agent_id"]==agent["id"]
    assert client.patch(path,headers=h,json={"assigned_queue":"IT Support"}).status_code==403
    assert client.patch(path,headers=h,json={"status":"Resolved"}).status_code==200
    assert client.get(path,headers=customer).json()["status"]=="Resolved"
    assert client.get("/api/reports/team",headers=manager).json()["agents"][0]["resolved"]==1


def test_manager_review_and_assignment(client):
    customer=register(client)
    manager=login(client,"manager@example.com")
    agent,h=create_agent(client,manager)
    item=ticket(client,customer,subject="uncertain issue").json()
    assert item["needs_review"] and item["assigned_queue"]=="Manual Review"
    path=f"/api/tickets/{item['id']}"
    assert client.get(path,headers=h).status_code==404
    r=client.patch(path,headers=manager,json={"assigned_queue":"Technical Support","agent_id":agent["id"]})
    assert r.status_code==200,r.text
    assert not r.json()["needs_review"] and r.json()["agent_id"]==agent["id"]
    assert client.patch(path,headers=manager,json={"assigned_queue":"IT Support"}).json()["agent_id"] is None
    assert client.get(path,headers=h).status_code==404
    assert client.get(path,headers=customer).json()["assigned_queue"]=="IT Support"


def test_settings_affect_new_predictions(client):
    manager=login(client,"manager@example.com")
    customer=register(client)
    assert client.get("/api/settings",headers=manager).json()["confidence_threshold"]==0.60
    assert client.patch("/api/settings",headers=manager,json={"confidence_threshold":0.99}).status_code==200
    assert ticket(client,customer).json()["needs_review"]
    assert client.patch("/api/settings",headers=manager,json={"confidence_threshold":1.5}).status_code==422


def test_password_revokes_sessions(client):
    h=register(client)
    r=client.post("/api/auth/password",headers=h,json={"old_password":PASSWORD,"new_password":"another-long-password"})
    assert r.status_code==200,r.text
    assert client.get("/api/auth/me",headers=h).status_code==401
    assert client.post("/api/auth/login",json={"email":"a@example.com","password":PASSWORD}).status_code==401
    assert client.post("/api/auth/login",json={"email":"a@example.com","password":"another-long-password"}).status_code==200


def test_search_and_pagination(client):
    a=register(client)
    for subject in ("Login issue","Network issue","Login timeout"):
        assert ticket(client,a,subject=subject).status_code==201
    result=client.get("/api/tickets",headers=a,params={"search":"login","limit":1,"offset":1}).json()
    assert result["count"]==2 and len(result["tickets"])==1
    assert "Login" in result["tickets"][0]["subject"]


def test_existing_sqlite_migration(client):
    from app.database import get_connection, init_db
    # Repeated initialization is safe and preserves existing records.
    h=register(client)
    item=ticket(client,h).json()
    init_db()
    assert client.get(f"/api/tickets/{item['id']}",headers=h).json()["id"]==item["id"]
    with get_connection() as db:
        assert db.execute("SELECT count(*) AS n FROM users").fetchone()["n"]==2


def test_activity_is_scoped(client):
    first=register(client)
    second=register(client,"Customer B","b@example.com")
    manager=login(client,"manager@example.com")
    item=ticket(client,first).json()
    assert client.get("/api/notifications",headers=second).json()["notifications"]==[]
    assert client.get("/api/notifications",headers=first).json()["notifications"][0]["ticket_number"]==item["ticket_number"]
    assert client.get("/api/notifications",headers=manager).json()["notifications"][0]["event"]=="created"


def test_import_legacy_tickets(client, monkeypatch):
    old = dict(id=25, ticket_number="TKT-000025", subject="Legacy issue", description="Old support request",
               customer_name="Demo user", customer_email="old@example.com", priority="Medium", status="Open",
               predicted_queue="Technical Support", confidence=.8, top_predictions=[], assigned_queue="Technical Support",
               assigned_agent=None, needs_review=False, model_version="legacy", inference_latency_ms=1,
               created_at="2026-12-26 10:00:00", updated_at="2026-12-26 10:00:00", resolved_at=None)
    migration_token = "unit-test-migration-token-only-123"
    monkeypatch.setenv("TICKETROUTER_LEGACY_IMPORT_TOKEN", migration_token)
    body = {"tickets":[old]}
    assert client.post("/api/admin/legacy-import",json=body).status_code == 403
    headers = {"X-Migration-Token":migration_token}
    assert client.post("/api/admin/legacy-import",headers=headers,json=body).json()["imported"] == 1
    assert client.post("/api/admin/legacy-import",headers=headers,json=body).json()["imported"] == 0
    manager=login(client,"manager@example.com")
    assert client.get("/api/tickets",headers=manager).json()["count"]==1
    assert client.get("/api/tickets/25",headers=manager).json()["ticket_number"]=="TKT-000025"
    customer=register(client,email="old@example.com")
    assert client.get("/api/tickets",headers=customer).json()["count"]==0
    assert ticket(client,customer).json()["id"]>25


def test_manager_recovery_is_one_time_and_preserves_tickets(client, monkeypatch):
    from app.auth import bootstrap_manager
    manager = login(client, "manager@example.com")
    customer = register(client)
    item = ticket(client, customer).json()
    new_password = "recovery-password-456"
    monkeypatch.setenv("TICKETROUTER_ADMIN_PASSWORD", new_password)
    # Ordinary restarts must not overwrite a manager's credential.
    bootstrap_manager()
    assert client.get("/api/auth/me", headers=manager).status_code == 200
    monkeypatch.setenv("TICKETROUTER_ADMIN_RESET_ID", "recovery-test-1")
    bootstrap_manager()
    assert client.get("/api/auth/me", headers=manager).status_code == 401
    assert client.post("/api/auth/login", json={"email": "manager@example.com", "password": PASSWORD}).status_code == 401
    r = client.post("/api/auth/login", json={"email": "manager@example.com", "password": new_password})
    assert r.status_code == 200
    recovered = auth(r.json())
    assert client.get("/api/tickets", headers=recovered).json()["count"] == 1
    assert client.get(f"/api/tickets/{item['id']}", headers=customer).status_code == 200
    bootstrap_manager()
    assert client.get("/api/auth/me", headers=recovered).status_code == 200

def test_google_disabled(client):
    assert client.get("/api/auth/google/config").json() == {"enabled": False}
    assert client.post("/api/auth/google/challenge").status_code == 503
    assert client.post("/api/auth/google/login", json={"credential":"fake"}).status_code == 503


def test_google_customer_identity_and_replay(client, monkeypatch):
    monkeypatch.setenv("TICKETROUTER_GOOGLE_CLIENT_ID", "example.apps.googleusercontent.com")
    from fastapi import HTTPException
    claims = {}
    def verify(credential, client_id):
        assert client_id == "example.apps.googleusercontent.com"
        if credential != "verified-test-credential":
            raise HTTPException(401, "Invalid Google credential")
        return dict(claims)
    monkeypatch.setattr("app.main.verify_google_credential", verify)
    def challenge(email, sub, verified=True):
        nonce = client.post("/api/auth/google/challenge").json()["nonce"]
        claims.update(sub=sub, email=email, email_verified=verified, nonce=nonce, name="Google Customer")
        return {"credential":"verified-test-credential"}
    assert client.get("/api/auth/google/config").json()["enabled"]
    payload = challenge("google@example.com","subject-1")
    assert client.post("/api/auth/google/login",json={"credential":"forged"}).status_code == 401
    r = client.post("/api/auth/google/login",json=payload)
    assert r.status_code == 200, r.text
    user = r.json()["user"]
    assert user["role"] == "customer"
    assert client.post("/api/auth/google/login",json=payload).status_code == 401
    assert client.get("/api/auth/google/status",headers=auth(r.json())).json()["google_only"]
    assert ticket(client,auth(r.json())).status_code == 201
    # Same subject, different verified email: identity is not keyed by email.
    r = client.post("/api/auth/google/login",json=challenge("changed@example.com","subject-1"))
    assert r.json()["user"]["id"] == user["id"]
    assert client.get("/api/tickets",headers=auth(r.json())).json()["count"] == 1
    assert client.post("/api/auth/google/login",json=challenge("unverified@example.com","subject-2",False)).status_code == 401
    assert client.post("/api/auth/google/login",json=challenge("manager@example.com","subject-3")).status_code == 409
    assert client.post("/api/auth/google/link",headers=login(client,"manager@example.com"),json=challenge("manager@example.com","subject-3")).status_code == 403


def test_google_existing_customer_must_link_explicitly(client, monkeypatch):
    monkeypatch.setenv("TICKETROUTER_GOOGLE_CLIENT_ID", "example.apps.googleusercontent.com")
    customer = register(client)
    claims = {"sub":"existing-google", "email":"a@example.com", "email_verified":True,"name":"Customer A"}
    monkeypatch.setattr("app.main.verify_google_credential", lambda credential, client_id: dict(claims))
    def payload(email):
        claims["email"]=email
        claims["nonce"]=client.post("/api/auth/google/challenge").json()["nonce"]
        return {"credential":"test"}
    assert client.post("/api/auth/google/login",json=payload("a@example.com")).status_code==409
    assert client.post("/api/auth/google/link",headers=customer,json=payload("other@example.com")).status_code==403
    assert client.post("/api/auth/google/link",headers=customer,json=payload("a@example.com")).status_code==200
    r=client.post("/api/auth/google/login",json=payload("a@example.com"))
    assert r.status_code == 200
    assert r.json()["user"]["id"] == client.get("/api/auth/me",headers=customer).json()["id"]
    assert not client.get("/api/auth/google/status",headers=customer).json()["google_only"]
    assert login(client,"a@example.com")


def test_soft_delete_restore_and_permissions(client):
    from app.database import get_connection, init_db
    customer = register(client)
    manager = login(client,"manager@example.com")
    agent, staff = create_agent(client,manager)
    item = ticket(client,customer).json()
    path = f"/api/tickets/{item['id']}"
    assert client.patch(path,headers=manager,json={"agent_id":agent["id"]}).status_code==200
    for headers, code in (({},401),(customer,403),(staff,403)):
        assert client.post(path+"/delete",headers=headers).status_code==code
        assert client.post(path+"/restore",headers=headers).status_code==code
    assert client.post(path+"/delete",headers=manager).json()["deleted_at"]
    assert client.post(path+"/delete",headers=manager).status_code==404
    for h in (customer,staff,manager):
        assert client.get("/api/tickets",headers=h).json()["count"]==0
        assert client.get("/api/reports/summary",headers=h).json()["summary"]["total_tickets"]==0
        assert client.get("/api/notifications",headers=h).json()["notifications"]==[]
    for h in (customer,staff):
        assert client.get("/api/tickets",headers=h,params={"deleted":True}).status_code==403
        assert client.get(path,headers=h).status_code==404
        assert client.get(path+"/history",headers=h).status_code==404
    assert client.patch(path,headers=manager,json={"status":"Closed"}).status_code==404
    assert client.patch(path,headers=staff,json={"status":"Resolved"}).status_code==404
    assert client.get("/api/tickets",headers=manager,params={"deleted":True}).json()["count"]==1
    assert client.get(path+"/history",headers=manager).json()["events"][0]["event"]=="deleted"
    init_db()
    with get_connection() as db:
        assert db.execute("SELECT count(*) AS n FROM tickets").fetchone()["n"]==1
    restored = client.post(path+"/restore",headers=manager).json()
    assert restored["deleted_at"] is None and restored["agent_id"]==agent["id"]
    assert restored["ticket_number"]==item["ticket_number"]
    assert client.get(path,headers=customer).status_code==200
    assert client.get(path+"/history",headers=staff).json()["events"][0]["event"]=="restored"
    assert client.get("/api/tickets",headers=manager,params={"deleted":True}).json()["count"]==0
    assert client.post(path+"/restore",headers=manager).status_code==404


def test_permanent_deletion_requires_manager_archived_ticket_and_matching_confirmation(client):
    from app.database import get_connection
    customer = register(client)
    manager = login(client,"manager@example.com")
    _, staff = create_agent(client,manager)
    item = ticket(client,customer).json()
    survivor = ticket(client,customer,subject="Keep this record").json()
    path = f"/api/tickets/{item['id']}"
    payload = {"confirm_ticket_number":item["ticket_number"]}
    for headers,code in (({},401),(customer,403),(staff,403)):
        assert client.post(path+"/purge",headers=headers,json=payload).status_code==code
    assert client.post(path+"/purge",headers=manager,json=payload).status_code==409
    assert client.post(path+"/delete",headers=manager).status_code==200
    for headers,code in (({},401),(customer,403),(staff,403)):
        assert client.post(path+"/purge",headers=headers,json=payload).status_code==code
    assert client.post(path+"/purge",headers=manager,json={"confirm_ticket_number":survivor["ticket_number"]}).status_code==409
    assert client.post(path+"/purge",headers=manager,json={}).status_code==422
    assert client.get(path+"/history",headers=manager).status_code==200
    response = client.post(path+"/purge",headers=manager,json=payload)
    assert response.status_code==200 and response.json()["purged"],response.text
    assert client.get(path,headers=manager).status_code==404
    assert client.get(path+"/history",headers=manager).status_code==404
    assert client.post(path+"/restore",headers=manager).status_code==404
    assert client.post(path+"/purge",headers=manager,json=payload).status_code==409
    assert client.get("/api/tickets",headers=manager,params={"deleted":True}).json()["count"]==0
    assert client.get(f"/api/tickets/{survivor['id']}",headers=customer).status_code==200
    with get_connection() as db:
        assert db.execute("SELECT count(*) AS n FROM tickets").fetchone()["n"]==1
        assert db.execute("SELECT count(*) AS n FROM ticket_events WHERE ticket_id=?",(item["id"],)).fetchone()["n"]==0
        assert db.execute("SELECT count(*) AS n FROM ticket_events WHERE ticket_id=?",(survivor["id"],)).fetchone()["n"]==1
        assert db.execute("SELECT count(*) AS n FROM users").fetchone()["n"]==3
