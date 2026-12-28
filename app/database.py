"""SQLite for local demos; PostgreSQL for durable hosted deployments."""
import os
import sqlite3
from pathlib import Path
from contextlib import contextmanager

DEFAULT_DB = Path(__file__).resolve().parents[1] / "ticketrouter.db"


class Connection:
    def __init__(self, raw, postgres=False):
        self.raw = raw
        self.postgres = postgres

    def execute(self, sql, params=()):
        if self.postgres:
            sql = sql.replace("?", "%s")
        return self.raw.execute(sql, params)


@contextmanager
def get_connection():
    url = os.getenv("DATABASE_URL", "")
    if url:
        import psycopg
        from psycopg.rows import dict_row
        raw = psycopg.connect(url, row_factory=dict_row)
    else:
        path = os.getenv("TICKETROUTER_DB", str(DEFAULT_DB))
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        raw = sqlite3.connect(path, timeout=15)
        raw.row_factory = sqlite3.Row
        raw.execute("PRAGMA foreign_keys = ON")
        raw.execute("PRAGMA busy_timeout = 15000")
    try:
        yield Connection(raw, bool(url))
        raw.commit()
    except BaseException:
        raw.rollback()
        raise
    finally:
        raw.close()


def init_db():
    with get_connection() as db:
        pk = "BIGSERIAL PRIMARY KEY" if db.postgres else "INTEGER PRIMARY KEY AUTOINCREMENT"
        db.execute(f"""CREATE TABLE IF NOT EXISTS users (
            id {pk}, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
            password_hash TEXT NOT NULL, role TEXT NOT NULL,
            queue TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        db.execute(f"""CREATE TABLE IF NOT EXISTS tickets (
            id {pk}, ticket_number TEXT UNIQUE, subject TEXT NOT NULL,
            description TEXT NOT NULL, customer_name TEXT NOT NULL,
            customer_email TEXT NOT NULL, priority TEXT NOT NULL DEFAULT 'Medium',
            status TEXT NOT NULL DEFAULT 'Open', predicted_queue TEXT, confidence REAL,
            top_predictions TEXT, assigned_queue TEXT, assigned_agent TEXT,
            needs_review INTEGER NOT NULL DEFAULT 0, model_version TEXT,
            inference_latency_ms REAL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, resolved_at TEXT
        )""")
        if db.postgres:
            columns = {r["column_name"] for r in db.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema=current_schema() AND table_name='tickets'")}
        else:
            columns = {r["name"] for r in db.execute("PRAGMA table_info(tickets)")}
        for column in ("customer_id", "agent_id"):
            if column not in columns:
                db.execute(f"ALTER TABLE tickets ADD COLUMN {column} BIGINT REFERENCES users(id)")
        db.execute("""CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id),
            expires_at BIGINT NOT NULL)""")
        db.execute(f"""CREATE TABLE IF NOT EXISTS ticket_events (
            id {pk}, ticket_id BIGINT NOT NULL REFERENCES tickets(id),
            actor_id BIGINT NOT NULL REFERENCES users(id), event TEXT NOT NULL,
            detail TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("""INSERT INTO settings(key,value) VALUES ('confidence_threshold','0.60')
                      ON CONFLICT(key) DO NOTHING""")
        db.execute("CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets(status)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_tickets_queue ON tickets(assigned_queue)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_tickets_customer ON tickets(customer_id)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_tickets_agent ON tickets(agent_id)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_events_ticket ON ticket_events(ticket_id)")
