# AgroOS Deployment Runbook

> **Status:** Operations runbook for the B2B product
> **Maintainer:** AgroOS Core Team
> **Last updated:** 2026-09
>
> This runbook covers frontend and backend deployment, environment
> variables, Moolre webhook registration, local webhook testing with
> ngrok, and post-deploy smoke tests.

---

## 1. Architecture Overview

```
Browser / USSD
     │
     ▼
Vercel (Frontend)          ← Vite + React dashboard
     │  VITE_API_URL
     ▼
Render (Backend)           ← FastAPI 
     │  DATABASE_URL
     ▼
Supabase (PostgreSQL)      ← farmer records, transactions, scores

Moolre ──webhook──▶ Render /webhooks/payment
```

---

## 2. Environment Variables

### 2.1 Backend (`backend/.env`)

Copy from `backend/.env.example` before running locally or deploying.

| Variable | Description | Example |
|---|---|---|
| `APP_ENV` | Runtime environment | `development` / `production` |
| `DEBUG` | Enable uvicorn reload and debug logging | `true` / `false` |
| `DATABASE_URL` | Supabase PostgreSQL connection string | `postgresql://user:pass@host:5432/db` |
| `DEFAULT_CURRENCY` | Platform currency | `GHS` |
| `MOOLRE_API_URL` | Moolre base API URL | `https://api.moolre.com` |
| `MOOLRE_API_KEY` | Moolre API key | `mk_live_...` |
| `MOOLRE_API_PUBKEY` | Moolre live public key (required for live API calls) | `mpk_live_...` |
| `MOOLRE_WEBHOOK_SECRET` | Secret for verifying webhook signatures | `whsec_...` |
| `AGROOS_USSD_CODE` | Complete approved AgroOS menu dial string | `*919*4020#` |
| `USSDK_HOOK_SECRET` | HMAC secret shared with USSDK hooks | `ussdk_...` |
| `DEFAULT_SMS_SENDER_ID` | Approved SMS sender ID | `AgroOS` |
| `SENTRY_DSN` | Optional Sentry DSN for backend error tracking | `https://...@sentry.io/...` |
| `AGRO_AI_REQUIRE_ARTIFACT` | Fail health check when synthetic model is used | `true` / `false` |
| `RATE_LIMIT_ENABLED` | Enable route-specific abuse protection | `true` |
| `RATE_LIMIT_LOGIN_PER_MINUTE` | Per-client login attempts | `10` |
| `RATE_LIMIT_WEBHOOK_PER_MINUTE` | Per-client Moolre/USSDK callbacks | `120` |
| `RATE_LIMIT_SMS_PER_MINUTE` | Per-client SMS send requests | `5` |
| `RATE_LIMIT_DUES_PER_MINUTE` | Per-client dues collection requests | `10` |
| `RATE_LIMIT_AUTH_PER_MINUTE` | Per-client limit for each of signup, password reset request/confirm, invite, accept-invite, change-password and pre-checkout | `10` |
| `RATE_LIMIT_REFRESH_PER_MINUTE` | Per-client session refreshes | `60` |
| `RATE_LIMIT_LOGIN_PER_ACCOUNT_IP` | Login attempts on one account from one address, per 15 minutes | `10` |
| `RATE_LIMIT_LOGIN_PER_ACCOUNT` | Login attempts on one account from all addresses that have not recently signed in to it, per 15 minutes | `100` |
| `TRUSTED_PROXY_HOPS` | Proxies in front of the app that append to `X-Forwarded-For` (see 2.3) | `0` |
| `MAX_LOAN_AMOUNT` | Largest loan in GHS, for requests and approvals. `0` = no limit | `0` |
| `REQUIRE_SEPARATE_LOAN_DISBURSER` | Stop the person who approved a loan from disbursing it | `false` |
| `PLATFORM_FEE_PERCENT` | Percent of member payments moved from a cooperative's own wallet. `0` = off | `2` |

> ⚠️ Never commit `.env` to the repository. It is in `.gitignore`.
> Use Render's environment variable dashboard for production secrets.

### 2.2 Frontend (`frontend/.env`)

Copy from `frontend/.env.example` before running locally or deploying.

| Variable | Description | Example |
|---|---|---|
| `VITE_API_URL` | Backend API base URL | `https://agro-os-api.onrender.com` |
| `VITE_COOPERATIVE_ID` | Default cooperative ID for dashboard API calls | `1` |

For local development:
```
VITE_API_URL=http://localhost:8000
```

For production (set in Vercel dashboard):
```
VITE_API_URL=https://agro-os-api.onrender.com
VITE_COOPERATIVE_ID=1
```

> `NEXT_PUBLIC_API_URL` is deprecated — do not use it. This is a Vite
> frontend; only `VITE_` prefixed variables are exposed to the browser.

### 2.3 Client addresses behind a proxy (`TRUSTED_PROXY_HOPS`)

Rate limits are counted per client address. Behind a proxy such as Render the
app only sees the proxy, so with the default of `0` every visitor shares one
budget. The per-account login limits stay off on Render in that state,
because otherwise anyone could lock anyone else out; the backend logs a warning
at startup.

`X-Forwarded-For` holds the real address, but callers can send that header
themselves. Each proxy appends the address it saw, so the app counts
`TRUSTED_PROXY_HOPS` entries from the right and ignores the rest. Too low and
you limit a proxy; **too high and callers can forge their address**.

To find the value on Render, start with `TRUSTED_PROXY_HOPS=1`, deploy, and:

1. Look up your public IPv4 address, e.g. `curl -4 https://ifconfig.me`.
2. Trigger the limit with a forged header (needs no account; use a made-up email):
   ```bash
   for i in $(seq 1 40); do
     curl -4 -s -o /dev/null -w "%{http_code}\n" -X POST \
       https://agro-os-api.onrender.com/auth/login \
       -H "Content-Type: application/json" \
       -H "X-Forwarded-For: 192.0.2.$i" \
       -d '{"email":"nobody@example.com","password":"wrong-password"}'
   done
   ```
3. Find `Rate limit reached rule=login client=...` (or `Login limit reached`)
   in the Render logs:
   - your own address: the value is right;
   - some other address: a proxy, so raise the value by one and repeat;
   - a `192.0.2.x` address, or no `429` at all: the value is too high, lower it.

Repeat the check if you put another proxy or CDN in front of the API.

Counters are held in memory by each process. They reset on restart, and running
several workers or instances multiplies every limit accordingly; use a shared
store before scaling out.

---

## 3. CORS Configuration

CORS is configured in `backend/main.py`:

```python
_origins = ["*"] if settings.app_env == "development" else [
    "https://agro-os.vercel.app",  # production frontend
]
```

**In development** (`APP_ENV=development`): all origins are allowed (`*`).
This covers `localhost:5173` and any preview URL automatically.

**In production** (`APP_ENV=production`): only `https://agro-os.vercel.app`
is allowed by default.

### Adding a new preview or staging URL

If Vercel generates a preview URL (e.g. `https://agro-os-git-feat-xyz.vercel.app`)
that needs to hit the production backend, update the `_origins` list in
`backend/main.py`:

```python
_origins = ["*"] if settings.app_env == "development" else [
    "https://agro-os.vercel.app",
    "https://agro-os-git-feat-xyz.vercel.app",  # add preview URL here
]
```

Then redeploy the backend on Render. Alternatively, move the allowed origins
list to an environment variable to avoid code changes per preview:

```python
# backend/app/config.py (future improvement)
CORS_ORIGINS: list[str] = ["https://agro-os.vercel.app"]
```

```
# backend/.env (production)
CORS_ORIGINS=https://agro-os.vercel.app,https://agro-os-git-feat-xyz.vercel.app
```

---

## 4. Frontend Deployment (Vercel)

1. Connect the `agro-os` GitHub repository to a Vercel project
2. Set the **root directory** to `frontend/`
3. Set the **build command** to `npm run build`
4. Set the **output directory** to `dist`
5. Add environment variable in Vercel dashboard:
   - `VITE_API_URL` → `https://agro-os-api.onrender.com`
6. Deploy — Vercel auto-deploys on every push to `main`

### Preview deployments
Vercel creates a unique URL for every PR branch. These preview deployments
use the same `VITE_API_URL` unless overridden. If pointing a preview at
the production backend, add the preview origin to CORS (see Section 3).

---

## 5. Backend Deployment (Render)

1. Connect the `agro-os` GitHub repository to a Render Web Service
2. Set the **root directory** to `backend/`
3. Set the **build command**:
   ```
   pip install -r requirements.txt
   ```
4. Set the **start command**:
   ```
   uvicorn main:app --host 0.0.0.0 --port 8000
   ```
5. Add all environment variables from Section 2.1 in the Render dashboard
6. Set `APP_ENV=production` and `DEBUG=false`
7. Deploy — Render auto-deploys on every push to `main`

### Render public URL
After first deploy, Render assigns a URL like:
```
https://agro-os-api.onrender.com
```
Copy this URL — you need it for:
- `VITE_API_URL` in Vercel
- Moolre webhook callback URL (Section 6)

---

## 6. Moolre Webhook Registration

Moolre fires a `POST` request to your backend when a payment completes.
The backend uses this to record the transaction and recalculate the
farmer's Trust Score.

### Webhook endpoint
```
POST /webhooks/payment
```

### Full callback URL (production)
```
https://agro-os-api.onrender.com/webhooks/payment
```

### Steps to register in the Moolre portal
1. Log in to the Moolre merchant/developer portal
2. Navigate to **Webhooks** or **Developer Settings**
3. Add a new webhook endpoint:
   - **URL:** `https://agro-os-api.onrender.com/webhooks/payment`
   - **Events:** payment completed, transfer completed (select all relevant)
4. Copy the webhook secret provided by Moolre
5. Set `MOOLRE_WEBHOOK_SECRET` in the Render environment variable dashboard
6. Save and test using Moolre's "Send test event" feature

> ⚠️ The webhook URL must be a public HTTPS URL. `localhost` will not work
> with Moolre. Use ngrok for local testing (Section 7).

### USSDK menu mapping

Set `USSDK_HOOK_SECRET` in Render and configure the same value in USSDK.
Map the production menu screens to these signed hooks:

| Screen | Hook |
|---|---|
| Check Loan Balance | `POST /ussdk/loan-balance` |
| Pay Dues | `POST /ussdk/pay-dues` |
| Request Loan | `POST /ussdk/loan-request` |
| Repay Loan | `POST /ussdk/loan-repayment` |
| Complete Pending Payment | `POST /ussdk/pending-payment` |
| Announcements | `POST /ussdk/announcements` |

The loan request screen sends `amount`, `purpose`, and, when needed,
`membership_id`. The pending-payment screen first stores the returned
`transaction_id`, then sends `otp_code` only from the farmer's USSD session.
Never add an OTP field to the dashboard.

### Render loan-reminder cron

Create a Render Cron Job with root directory `backend/`, the same
`DATABASE_URL`, Moolre SMS credentials, and `AGROOS_USSD_CODE` as the API.
Run it daily with:

```bash
python -m app.jobs.send_loan_reminders
```

The job sends idempotent reminders seven, three, and one day before the
repayment date, on the due date, and at controlled overdue intervals. It never
creates a transaction or initiates a Moolre debit.

### Commerce and settlement rollout

Run the latest Alembic migration before enabling Commerce navigation. The
commerce tables store intake, aggregation, buyer sales, verified receipts,
settlement snapshots, deductions, and payout attempts.

Before rollout, back up the production database and confirm Alembic reports
`009_market_settlement` as the active revision. This migration introduces
financial records and its downgrade removes the commerce tables, so production
rollback should restore the pre-deployment backup rather than run a destructive
downgrade after live intake or settlement data has been recorded.

Production access must include at least two active authorized users because:

- the user recording buyer-payment evidence cannot verify the same receipt;
- the user preparing/reviewing a settlement cannot provide every approval
  required to release farmer payouts.

Use the same verified Moolre transfer account as loan disbursement. Settlement
payout references are durable and must not be altered between retries. After
deployment, smoke-test one failed transfer and confirm only that line is
eligible for retry.

---

## 7. Local Webhook Testing with ngrok

When developing locally, Moolre cannot reach `localhost:8000`. Use ngrok
to expose your local backend over a public HTTPS URL.

### Setup
```bash
# Install ngrok (if not already installed)
# https://ngrok.com/download

# Start your local backend first
cd backend
uvicorn main:app --reload

# In a separate terminal, expose port 8000
ngrok http 8000
```

ngrok will output a public URL like:
```
Forwarding  https://abc123.ngrok-free.app -> http://localhost:8000
```

### Register the ngrok URL with Moolre
Use this as your temporary webhook callback URL in the Moolre portal:
```
https://abc123.ngrok-free.app/webhooks/payment
```

Update `MOOLRE_WEBHOOK_SECRET` in your local `backend/.env` with the
secret from the portal.

### Test the webhook flow
1. Trigger a test payment via the Moolre sandbox USSD flow
2. Watch your local FastAPI logs — you should see the webhook hit
3. Verify the transaction is recorded in Supabase and the Trust Score updates

> ngrok URLs change every session on the free plan. Re-register the URL
> in the Moolre portal each time you restart ngrok, or use a paid ngrok
> plan with a fixed subdomain.

---

## 8. Preview vs Production Environment Separation

| | Local | Preview (Vercel PR) | Production |
|---|---|---|---|
| `APP_ENV` | `development` | `development` | `production` |
| CORS | `*` (all origins) | `*` (all origins) | `https://agro-os.vercel.app` only |
| Database | Local / Supabase dev branch | Supabase dev branch | Supabase production |
| Moolre keys | Sandbox keys | Sandbox keys | Live keys |
| Webhook URL | ngrok | ngrok / Render preview | Render production |
| Data | Synthetic Golden Path seed (`SEED_DEMO_DATA=true`) | Synthetic seed | Real cooperative data; seed and demo-reset are disabled (`APP_ENV=production`) |

> Never use live Moolre keys or production Supabase credentials in local
> or preview environments.

---

## 9. Post-Deploy Smoke Test Checklist

Run these checks after every production or staging deployment.

### 9.1 Health checks

Use the lightweight liveness endpoint to confirm that the API process is up:
```bash
curl https://agro-os-api.onrender.com/health/live
```

Use readiness for database and model availability:
```bash
curl https://agro-os-api.onrender.com/health/ready
```

`/health/ready` returns HTTP 503 with `database: "fail"` when PostgreSQL is
unreachable. In production it also returns 503 when the required Agro-AI
artifact is unavailable. Keep Render's health-check path on `/health` until the
production model artifact is deployed; then switch it to `/health/ready`.

The existing aggregate endpoint remains available for frontend cold-start
warming and operational diagnostics:
```bash
curl https://agro-os-api.onrender.com/health
```
Expected response:
```json
{
  "status": "healthy",
  "model_ready": true,
  "model_version": "agro-ai-rf-v1",
  "feature_schema_version": "agro-ai-features-v1",
  "artifact_source": "..."
}
```

### 9.2 API root
```bash
curl https://agro-os-api.onrender.com/
```
Expected response:
```json
{
  "message": "Welcome to AgroOS API",
  "version": "1.0.0",
  "environment": "production",
  "currency": "GHS",
  "docs": null
}
```

> When `APP_ENV=production`, `/docs` and `/redoc` are disabled. The `docs`
> field in the root response is `null`.

### 9.3 Interactive API docs (development only)

Open in browser when running locally or with `APP_ENV=development`:

```
http://localhost:8000/docs
```

In production (`APP_ENV=production`), `/docs` and `/redoc` return 404.

### 9.4 Farmers list (Agro-AI)
```bash
curl https://agro-os-api.onrender.com/api/farmers
```
Should return the synthetic `DEMO_FARMERS` list with Agro-AI scores.

### 9.5 CORS check
```bash
curl -H "Origin: https://agro-os.vercel.app" \
     -I https://agro-os-api.onrender.com/health
```
Response headers should include:
```
access-control-allow-origin: https://agro-os.vercel.app
```

### 9.6 Frontend loads
Open `https://agro-os.vercel.app` in a browser. The dashboard should load
and display farmer data from the backend (network tab — API calls should
return 200).

### 9.7 Webhook reachability (production)
Send a test event from the Moolre portal to
`https://agro-os-api.onrender.com/webhooks/payment`. Check Render logs for
a 200 response.

---

## 10. References

- `backend/main.py` — CORS configuration, router registration, health endpoints
- `backend/app/config.py` — settings loaded from `.env`
- `backend/.env.example` — full environment variable reference
- `README.md` — technology stack and monorepo structure
- `docs/scoring-systems.md` — Trust Score webhook flow
- `docs/data-privacy.md` — data handling for production deployments
