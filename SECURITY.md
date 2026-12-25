# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in AgroOS, please do not open a
public GitHub issue. Contact the maintainers directly via the project
repository or private communication channels.

We will acknowledge receipt within 48 hours and aim to resolve confirmed
issues before any production deployment.

## Scope

The following areas are in scope for security review:

- FastAPI backend endpoints (authentication, input validation)
- Tenant isolation (API-only tenancy; see [Tenant Isolation](#tenant-isolation))
- Payment webhook signature verification
- Environment variable and secret handling (.env.example hygiene)

## Authentication Model

The backend uses JWT-based authentication with configurable token TTL.
JWTs include `cooperative_id` and `role`. Roles are the `Role` enum in
`backend/app/auth/roles.py` (`admin`, `finance_officer`, `field_officer`,
`operations_officer`, `sales_officer` for cooperatives; `admin`, `farm_owner`,
`farm_manager`, `supervisor` for solo farms). `admin` can manage everything in
its cooperative including team access and billing; every other role is limited
to the write operations listed in the role matrix in `docs/api-contract.md`
and receives `403` elsewhere.
Authenticated reads and writes are constrained to the user's cooperative;
request body and query-string cooperative IDs cannot override that scope.

New passwords need at least 8 characters and at most 72 bytes (bcrypt's limit).
Changing a password requires the current one, except for the forced first
change. A change or reset revokes every refresh token and invalidates access
tokens already issued, which carry a keyed fingerprint of the password hash.

Replaying a rotated refresh token revokes every session for that user. A replay
within 30 seconds of the rotation is only refused, because two browser tabs can
refresh at once; theft replayed inside that window is therefore not detected.

Emails are stored lower-case and matched case-insensitively.

Password reset and staff invitations use 15-minute, single-use tokens. There
is no email provider yet: tokens are written to the backend log for an
operator to relay. Delivery through an `EmailProvider` port and a short
production token TTL are tracked in
[#248](https://github.com/Bempong-Sylvester-Obese/agro-os/issues/248).

Production deployments must set `AUTH_ENABLED=true`.

| Setting | Default | Behaviour |
|---|---|---|
| `AUTH_ENABLED=false` | Local tests/development only | Routes retain local-development compatibility |
| `AUTH_ENABLED=true` | Staging / production | Every non-public route requires `Authorization: Bearer <token>` |

Public routes are limited to signup/login/refresh/logout, password-reset and
accept-invite, the public role catalogue, root and health probes, and the
configured webhook callback paths (see `WEBHOOK_CALLBACK_PATH` in config).

## Token Configuration

| Setting | Default | Description |
|---|---|---|
| `ACCESS_TOKEN_EXPIRE_MINUTES` | 0 → 60 in production, 10080 (7 days) otherwise | JWT access-token TTL. Production refuses values above 1440 (24h). |
| `REFRESH_TOKEN_EXPIRE_DAYS` | 14 | Lifetime of the opaque rotating refresh token (`POST /auth/refresh`) |
| `EMAIL_PROVIDER` | `log` | Staff email adapter (`log` writes invite/reset links to the app log; `smtp` delivers) |
| `SECRET_KEY` | (required in production; default refused) | HMAC-SHA256 signing secret for JWTs |
| `ADMIN_PASSWORD` | (required when `AUTH_ENABLED=true`; default refused) | Bootstrap admin credential |

## Demo Feature Gating

Features intended only for demonstration or which carry elevated risk are
gated behind feature flags and must not be active in production:

| Feature | Gate | Production behaviour |
|---|---|---|
| Golden Path seed | `SEED_DEMO_DATA=true` | Refused at startup validation; also disabled on Render |
| Demo reset API / Settings panel | `Settings.is_production` | `404` |
| Demo purge CLI | `--allow-production` flag | Refuses without the flag (exit 2); `--dry-run` allowed |
| Unauthenticated routes | `AUTH_ENABLED=false` | Refused at startup validation |
| Unsigned payment webhooks | `MOOLRE_WEBHOOK_SECRET` unset | Refused at startup validation |
| Staff transaction status edits | `Settings.is_production` | `404` |

All production checks go through `Settings.is_production`, which accepts
`production`/`prod` in any casing; see `docs/api-contract.md` → *Demo data in
production*.

## Webhook Security

| Endpoint | Verification |
|---|---|
| `POST /webhooks/payment` | HMAC-SHA256 via provider-specific header when webhook secret is set |
| `POST /webhooks/ussd` (alias `/webhooks/moolre/ussd`) | Query-string shared secret via `MOOLRE_USSD_SECRET` |
| `POST /ussd/callback` | Query-string shared secret via `USSD_CALLBACK_SECRET` |
| `POST /ussdk/*` | HMAC-SHA256 via `X-USSDK-Signature` and `USSDK_HOOK_SECRET` |

When the webhook secret is unset, payment webhook signature checks are
skipped (development/sandbox only). Production deployments must set the secret.

USSD callbacks fail closed in production when their endpoint-specific secret is
unset. Development and test environments may omit these secrets.

## Tenant Isolation

**Decision: API-only tenancy.** Cross-cooperative isolation is enforced solely
by the FastAPI layer; no row-level security (RLS) policies are deployed or
relied on. RLS is switched on with no policies (migration 026) only so that
Supabase's own REST API serves nothing; the backend owns the tables and is
exempt. The full decision record, requirements table, and threat
model live in
[docs/architecture/tenancy-decision.md](docs/architecture/tenancy-decision.md).

What that means in practice:

1. **Scope comes from the JWT.** Protected route handlers call
   `enforce_cooperative_scope` or `require_cooperative_scope`, which replace
   any cooperative ID in the path, query string, or body with the
   authenticated user's cooperative. Mismatches return 403; unknown IDs 404.
   Covered by `backend/tests/test_auth_rbac.py`.

2. **Production requires authentication.** `APP_ENV=production` with
   `AUTH_ENABLED=false` fails startup validation.

3. **Clients never hold database access.** The frontend ships no Supabase or
   Postgres SDK, no connection string, and no `VITE_SUPABASE_*` /
   `VITE_DATABASE_*` variables; `frontend/src/security/noDirectDatabaseAccess.test.js`
   fails the build's test run if any appear. `DATABASE_URL`, `SECRET_KEY`, and
   provider secrets are configured only on the backend host.

4. **Referential integrity cannot cross tenants.** Alembic
   cooperative-consistency constraints keep memberships, loans, and
   transactions within one cooperative.

5. **Organizations do not widen scope.** Enterprise organizations group
   cooperatives for billing only. An organization admin still holds a single
   cooperative scope; changing it is an explicit, audited
   `POST /organizations/{id}/switch` that re-issues the JWT, and
   `/organizations/{id}/*` is 404 for any organization other than the caller's.
   Covered by `backend/tests/test_organizations.py`.

The SQL under `supabase/migrations/*_rls_policies.sql` is reference material
only: it is not applied by Alembic, it targets Supabase Auth roles AgroOS does
not use, and the backend's owner-level connection would bypass it regardless.
Compromise of the backend host or `DATABASE_URL` therefore yields cross-tenant
access; this is the accepted residual risk of the decision (threat T5 in the
decision record). The prerequisites for adding database RLS as a later
defense-in-depth layer are listed there under *Future work*.

## Rate Limits

Abuse-sensitive POST routes use per-client, one-minute limits: login 10,
webhook callbacks 120, SMS sends 5, dues collection 10, session refresh 60, and
10 each for signup, password reset, invites, change-password and pre-checkout.
Login attempts on one account are also limited over 15 minutes: 10 per address
and 100 in total, with addresses that signed in to it recently exempt from the
total so the owner is not locked out. A rejected request returns HTTP 429 with
`Retry-After`. Limits can be adjusted with the `RATE_LIMIT_*` environment
variables; health probes are always exempt.

Behind a proxy, set `TRUSTED_PROXY_HOPS` so clients are told apart; see
[docs/deployment.md](docs/deployment.md). Counters are kept in each process.

## Data Privacy

AgroOS collects and processes farmer PII including names, phone numbers,
financial transactions, credit scores, and SMS content. For the full data
handling policy, PII categories, access scope, SMS consent requirements,
and retention schedule, see [docs/data-privacy.md](docs/data-privacy.md).
