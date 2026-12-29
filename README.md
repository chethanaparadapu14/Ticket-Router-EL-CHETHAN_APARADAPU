# TicketRouter — Chethan Aparadapu

Faculty reference implementation for the FDE programme, extended into an AI-powered support application. The existing DVC training pipeline, model files/release, MLflow experiment tracking and Evidently workflow remain separate from the application.

## Application v2

- Customer registration, login, submission, dashboard and personal ticket history.
- Managers: overview, tickets, queue/agent assignment, manual review, team performance, analytics, agent provisioning, routing threshold.
- Agents: queue-scoped available tickets, claiming, assigned-ticket workspace, status changes.
- Authenticated API, password hashing, expiring revocable sessions, account-scoped data, event history, notifications, search and pagination.
- SQLite for local testing; optional PostgreSQL via `DATABASE_URL` for durable hosting.

### Run locally

Install the existing model release (config.json, model.pt, featurizer.json under models/) and requirements:

```bash
pip install -r requirements-serve.txt
pip install torch --index-url https://download.pytorch.org/whl/cpu
# Set TICKETROUTER_ADMIN_EMAIL and TICKETROUTER_ADMIN_PASSWORD privately in your shell.
# A unique password of at least 12 characters is required.
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

In frontend: `npm ci`, set `VITE_API_BASE_URL=http://localhost:8000`, then `npm run dev`.
Create customer accounts on the sign-in screen. The initial manager is created only when valid admin environment variables are configured; a manager creates agents in Settings. Never commit passwords or session tokens.

### Render rollout (coordinate backend and frontend)

1. Keep the current live services until the new version passes CI. Back up any existing tickets before replacing a service or changing DB configuration.
2. Configure backend Environment variables securely: `TICKETROUTER_ADMIN_EMAIL`, `TICKETROUTER_ADMIN_PASSWORD` (12+ unique characters), optional `TICKETROUTER_ADMIN_NAME`, and `TICKETROUTER_CORS_ORIGINS` set to the exact frontend origin. Do not use real customer details in a public demo.
3. For persistent storage provide a managed PostgreSQL instance's private connection string in `DATABASE_URL` (provisioning/cost must be selected by the owner). Alternatively use a durable mounted disk with `TICKETROUTER_DB=/path/on/persistent/disk/ticketrouter.db`. Without persistent storage free Render SQLite contents, users and sessions can vanish on restart. The SQLite schema migration is additive. For a database-engine migration, set a unique, random, private `TICKETROUTER_LEGACY_IMPORT_TOKEN` of at least 24 characters on the backend, then submit the trusted old API export as `{tickets: [...]}` to `POST /api/admin/legacy-import` with that token in the `X-Migration-Token` header over HTTPS. It accepts one import and preserves IDs, leaving legacy customer identities unlinked. Remove the token after confirming the imported rows. Never commit customer records or store them in environment variables.
4. Merge the approved changes. The existing GitHub Actions publishes an image with the existing model release. Wait for the image build; deploy the new image on the backend. Check `/health` returns `api_version: 2` and `model_loaded: true`. Update/rebuild frontend pointing at that API. Frontend and backend must be upgraded together.
5. Register a fictional customer, submit a ticket, sign in with manager account, create an agent privately, assign/claim/resolve, then verify the customer status and history. Check that a second customer cannot read the ticket.
6. Keep the current MLflow service unchanged. Evidently is deferred; the existing monitor fetches the old anonymous tickets endpoint and will require an authorized privacy-safe monitoring data path before it is deployed against v2.
7. If rolling back, restore both frontend and backend versions together. Do not delete or overwrite the database while resolving deployment issues.

### Verification / limits

`python -m pytest -v` (API tests use a mocked predictor; model tests use PyTorch).
`cd frontend && npm ci && npm run lint && npm run build`.

Public self-registration is for a college demonstration; email ownership verification, password reset/email delivery, distributed rate limiting, security review, and backup/restore operations are required for a real production customer system. Account identity is a generated user ID; old anonymously created tickets are not automatically claimed by a newly registered account with the same email. Managers can still view legacy rows. No model retraining or automated promotion is performed by this application release.

CI preserves model-v1.0.0. A new model release and an explicit validation/promotion process are required for changing production weights. MLflow and DVC remain independent.

## Optional Sign in with Google (customers)
The feature is disabled by default and ordinary password sign-in remains available.
Create an OAuth Web client in Google Cloud Console, configure OAuth branding/audience, and add
`https://ticketrouter-chethan.onrender.com` as an authorized JavaScript origin (no trailing slash).
For a local frontend add its exact localhost origin. Only request the standard identity scopes.
Set `TICKETROUTER_GOOGLE_CLIENT_ID` on the **backend** Render environment and redeploy the latest
Docker image. Do not commit a client secret; this Google Identity Services popup integration
needs only the public client ID. The frontend gets a short-lived, one-use nonce from the API
and displays the Google-provided button only when configured. Google tokens are verified on
the server (signature, issuer, audience, expiry, verified email, nonce); sessions use the existing
application session mechanism. Google identity uses the stable subject, not email alone.
Existing customers must sign in with their password and link Google under Account settings.
A new Google user is always a customer. Managers and agents retain their existing credentials.
Google-only customers manage their password through Google. Disable the feature by removing
the client ID; keep it enabled if Google-only users need to access their accounts.
Once configured, test a real Google login in a browser; test users may be required when the
OAuth app is in testing mode. See https://developers.google.com/identity/gsi/web/guides/get-google-api-clientid.

## Recoverable ticket deletion
Managers can move a ticket into **Deleted tickets** from All Tickets → View → Delete ticket.
The existing ticket row, assignment, status and history are preserved; deleted tickets
are excluded from ordinary lists, dashboards, reports, notifications and agent/customer access.
Managers can view deleted tickets and restore them with the same ID. Both actions are
recorded in ticket history. Managers may also permanently delete an already-deleted
ticket by typing its exact ticket number in the confirmation. This atomically removes
the ticket row and its event history; users, other tickets and model data are untouched.
Permanent deletion cannot be reversed without a database backup.
