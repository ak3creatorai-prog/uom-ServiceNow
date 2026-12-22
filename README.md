# UoM ServiceNow

Flask service-desk application for **Incident Management** and **Service Requests**, using SQLAlchemy, Supabase PostgreSQL/Auth, private Supabase Storage, and server-rendered Bootstrap/Jinja UI. This README describes the current UNow project, including dual user provisioning.

> **Release status:** The application includes initial production hardening, but **must not be treated as production-approved** until the security, recovery, staging and operational checks below pass.

## 1. Features

- **Authentication and administration:** Supabase Auth login, generated temporary passwords or email invitations, mandatory password setup, security audit history; Admin/Agent/Viewer roles; user and team management; multiple team memberships; 30-minute inactivity timeout.
- **Incidents:** `INC-000001` numbering, categories/subcategories, priority P1–P4, assignment and team transfers, controlled lifecycle, resolution/review/reopen/cancel actions, comments newest first, automatically generated assignment/status activity, audit history, private attachments.
- **Service Requests:** `SR-000001` numbering, separate categories, High/Medium/Low priorities, assignment, comments/activity, completion with summary, Admin cancellation. Completed/Cancelled requests are terminal; **no SLA applies**.
- **Incident SLAs:** response and resolution business-time targets, pauses, warning/breach indicators, reopening cycles, dashboard and analytics.
- **Dashboard and reports:** permission-scoped KPIs, ticket filters, recent tickets, CSV/XLSX exports, and incident SLA compliance analytics.
- **UI:** forest-green/ivory palette, dedicated Incident/Request detail pages, separate comment composer, latest-first comment cards and system activity cards. Incident SLA cards appear below Workflow Actions in full-width rows.

## 2. Prerequisites

- Python 3.11+ and a virtual environment.
- Supabase PostgreSQL database and Auth project.
- Existing `ims` schema with Alembic migrations applied. The latest revision is `0003_dual_user_activation` (23 application tables).
- A **private** Supabase Storage bucket for incident attachments.
- A valid Admin account in both Supabase Auth and `ims.app_users` (linked by Auth user ID).

## 3. Local setup (Windows PowerShell)

```powershell
cd E:\UoM-ServiceNow\uom-service-now
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env  # only if .env does not already exist
# Configure .env with your own values; never commit it.
flask --app run.py db current
flask --app run.py routes
flask --app run.py run
```

Open `http://127.0.0.1:5000/`. If you already have a working `.env`, **keep it unchanged** when updating code. Do not run `flask db init`, `db.create_all()` or regenerate the initial migration.

### Environment variables

Use `.env.example` for local settings and `.env.production.example` for deployment placeholders. Key variables include:

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | Supabase PostgreSQL connection; use TLS and a suitable pooler |
| `SECRET_KEY` | Long, random Flask signing secret |
| `SUPABASE_URL` | Supabase project URL |
| `SUPABASE_ANON_KEY` | Publishable/anon key used by authentication integration |
| `SUPABASE_SECRET_KEY` | **Server-only** privileged key for invitations and private Storage |
| `SUPABASE_ATTACHMENTS_BUCKET` | Private bucket; typically `incident-attachments` |
| `PUBLIC_BASE_URL` | Public app origin for invitation callbacks |
| `SESSION_COOKIE_SECURE` | Set to `1` when using HTTPS |
| `APP_ENV` | Set to `production` for production checks |
| `FLASK_DEBUG` | Must be `0` in production |

Configure Supabase Auth redirect allowlist to include `<PUBLIC_BASE_URL>/accept-invite`. For real invitations, configure an appropriate SMTP provider. Do not put privileged keys in client-side HTML or JavaScript.

## 4. Application navigation

| Function | URL |
|---|---|
| Dashboard | `/` |
| Login | `/login` |
| Users | `/admin/users` |
| Teams | `/admin/teams` |
| Incidents | `/incidents/` |
| Create incident | `/incidents/new` |
| Incident categories (Admin) | `/incidents/categories` |
| Service Requests | `/service-requests/` |
| Create request | `/service-requests/new` |
| Request categories (Admin) | `/service-requests/categories` |
| Ticket reports | `/reports/` |
| SLA analytics | `/sla-analytics/` |
| Health | `/health` (basic process check, not a DB connectivity probe) |

## 5. Permissions and ticket rules

- **Admin:** organization-wide visibility, user/team/category administration, team transfers and cancellations.
- **Agent:** can create and manage authorized tickets; visibility is based on owning-team membership, creator or current assignee. Assignment rights are validated server-side.
- **Viewer:** read-only access to authorized tickets; may download authorized attachments, but cannot create or modify tickets or comments.
- **Incident flow:** New → Assigned → In Progress → Resolved → Review → Closed, with Pending Information and On Hold paths. Current assignee controls resolution/review/closure; resolution summary is mandatory. Review rejection returns to In Progress. Reopening requires a reason and starts a new SLA cycle. Admin-only cancellation requires a reason.
- **Service Request flow:** New → Assigned → In Progress → Completed, with On Hold and Admin-only Cancelled paths. Completion requires a summary; terminal states cannot be reopened.
- **Comments:** append-only records, newest first; system-generated entries track assignment/team changes and workflow activity. Existing entries are not replaced.
- **Attachments:** JPG/JPEG, PNG, PDF, TXT, LOG; max 10 MiB per file and five active attachments per incident; stored privately. Removal is a soft-delete; underlying object retention/recovery requires an operational policy.

## 6. Incident SLA policy

| Priority | Response | Resolution |
|---|---:|---:|
| P1 | 15 minutes | 4 hours |
| P2 | 1 hour | 8 hours |
| P3 | 4 hours | 24 hours |
| P4 | 8 hours | 72 hours |

Business time is Monday–Friday **09:00–17:00 Europe/London**, excluding England/Wales bank holidays and any configured database overrides. Response completes at first In Progress. Resolution provisionally completes on Resolved, finalizes on review approval, and resumes the same cycle after rejection while excluding Resolved/Review waiting time. Pending Information and On Hold pause applicable clocks. Warning begins at 75%; breach at 100%. Reopened incidents get new SLA cycles.

For **existing incidents** after enabling the SLA implementation, run once (safe to rerun):

```powershell
flask sla-backfill
```

SLA indicators and analytics are calculated when pages load. There is **no scheduled SLA notification or threshold evaluation worker** yet; event persistence occurs on relevant workflow transitions.

## 7. Reporting

- `/reports/`: filtered incident/request report, paginated at 25 records, CSV and Excel exports up to **10,000 matching tickets** per download.
- `/sla-analytics/`: incident-only compliance, team performance and SLA health, with filtered CSV/Excel exports up to **2,000 incidents** per request.
- Report visibility follows the same Admin/Agent/Viewer ticket access rules. Exports may contain sensitive operational information; distribute only to authorized users.

## 8. Testing and verification

```powershell
python -m pytest -q
python -m compileall -q app tests
flask --app run.py routes
```

Before release, manually verify login/logout/invitations, role boundaries, cross-team ticket visibility, incident and request workflows, concurrent/stale edits, comments and activity order, private attachment upload/download/removal, dashboard counts, CSV/XLSX output, and SLA calculations including DST, bank holidays, pause/resume, rejected review and reopened incidents.

## 9. Production / staging deployment

1. **Staging first:** use isolated Supabase resources and a private Storage bucket; configure HTTPS domain and environment variables from `.env.production.example`.
2. **Database:** review and apply Alembic migrations once from a trusted environment, not automatically on every serverless invocation. Verify TLS, least privilege, pooling and backup/point-in-time recovery.
3. **Hosting:** deploy the existing Vercel Python entrypoint `api/index.py`; verify function duration, cold starts, connection handling and large attachment operations.
4. **Security:** enable distributed login/API rate limiting at the edge or persistent backend, check CSRF, secure cookies, headers, no debug, and perform cross-role IDOR/authorization tests.
5. **Storage and privacy:** keep the bucket private and privileged key server-only; establish malware-scanning, retention/deletion and recovery policies.
6. **Operations:** configure centralized error logging, alerts, monitoring, restore drills, incident response and access review.
7. **Acceptance:** run end-to-end staging tests and sign off before promoting production traffic.

Phase 7 introduces a 12 MiB request cap, stricter CSRF validation, security headers and production configuration checks. These are **initial controls**, not a substitute for the outstanding release gates above. The current Flask session uses signed client-side cookies; evaluate server-side revocation if needed.

## 10. Database and upgrade notes

The project includes `migrations/` with revisions `0001_initial`, `0002_activation_status`, and `0003_dual_user_activation`. Back up your code, `.env`, database and private Storage before deploying changes. Use `python -m flask --app wsgi:app db current` to inspect the applied revision; only run `db upgrade` after reviewing migration scripts and the target environment. See the dual provisioning update steps below.

## 11. Known limitations

- No automatic background SLA warning notifications or periodic breach processing.
- No built-in distributed rate limiting; required before public deployment.
- Private attachment objects are retained after soft deletion; implement a retention/cleanup process and malware scanning policy.
- Dashboard/SLA analytics compute SLA state at request time and may need optimization for larger datasets.
- Live staging, backup restore and security acceptance testing remain necessary before production release.

---

**Documentation policy:** This is the single application README. `migrations/README` is retained as tooling documentation; previous `PHASE*_README.md` files are intentionally removed from this distribution.


## Dual user provisioning update (0003)

### Deploy the patch

This ZIP is a changed-files-only overlay for the latest UNow project, including the previously installed transparent logo and favicon branding update. Apply the branding patch first if you have not already done so. Do not replace your project folder, `.env`, or `.venv`.

1. Extract the changed files directly into the project root (allow replacement of existing files).
2. Activate your existing virtual environment in PowerShell:

   ```powershell
   cd E:\UoM-ServiceNow\uom-ServiceNow
   .\.venv\Scripts\Activate.ps1
   python -m flask --app wsgi:app db current
   python -m flask --app wsgi:app db upgrade --sql 0002_activation_status:0003_dual_user_activation > migration_0003_preview.sql
   ```

3. Review the SQL; the expected current revision for this patch is `0002_activation_status`. Verify the configured database is the intended Supabase project. Take an on-demand backup or snapshot before migration. Never run the migration on an unintended database.
4. Apply the migration once, preferably in a short maintenance window before deploying the new app:

   ```powershell
   python -m flask --app wsgi:app db upgrade
   python -m flask --app wsgi:app db current
   ```

   Expected result: `0003_dual_user_activation (head)`. Existing active accounts remain active; previously pending invitations are mapped to the email activation method. A new `ims.user_security_audit` table records account events (actor, target, method and time, without passwords or tokens). It is not a new UI screen.

5. Test locally with the correct HTTPS settings for the environment:

   ```powershell
   python -m pytest -q
   python -m flask --app wsgi:app run
   ```

   The automated tests use an isolated in-memory database and mocked Supabase calls. They do not verify real email delivery or live PostgreSQL locks.
6. Commit the source files and migration to GitHub; deploy the new revision to Vercel. Do not commit `.env` or migration previews containing environment-specific information. No new environment variables or dependencies are required. The production `PUBLIC_BASE_URL` must still be the deployed HTTPS origin, with `/accept-invite` on the Supabase Auth redirect allowlist. Direct creation does not send email.

### Admin workflows

- **Create user** defaults to **Create with temporary password (no email)**. A strong unique password is generated by the server and shown in the immediate no-cache POST response; it is never put in Flask cookies, application tables, or application logs. Copy and share securely; leave the page after copying. If lost, generate a replacement via Manage user. Do not share in public channels.
- The alternative is **Send email invitation**. It uses the existing invitation flow, subject to Supabase mail settings and rate limits.
- Inactive and pending accounts have **Activate account**, with both methods. Pending accounts can switch method or issue a replacement. Deleted accounts remain non-reactivatable, as previously agreed.
- Active accounts have **Reset password**, with both methods. The user's UNow sessions are invalidated immediately and the account is blocked until setup completes. The existing team memberships and assigned tickets remain intact: password reset is a temporary access lock, not business deactivation. Self-reset through Admin is blocked; ask another Admin. A sole Admin must use the operator's verified Supabase recovery process instead.
- If resetting/reactivating fails after revocation, the account stays inactive; inspect Supabase Auth logs and retry from Activate account. No old UNow session is restored.
- Temporary credentials expire after 24 hours **in UNow**. The first verified temporary login opens a restricted setup session (30-minute maximum). The user re-enters the temporary password and supplies a different matching password (at least 12 characters; at most 72 UTF-8 bytes to avoid bcrypt truncation). The dashboard and protected endpoints remain blocked until Supabase confirms the change.
- Email activation requires a verified, sufficiently recent Supabase email/OTP authentication reference (AMR), not a password login token. Existing email link templates must use the original implicit invite/recovery flow to `/accept-invite`. If a previously issued email link fails, request a fresh link.
- When changing a password in Supabase externally, use the UNow reset flow for application-level session invalidation. Direct Supabase authentication outside UNow is not subject to UNow's 24-hour expiry or local access rules. Keep `ims` outside exposed schemas and verify that private storage and all exposed tables do not provide authenticated users broad direct access. Existing Supabase JWTs may remain valid until expiry; UNow has its own per-user session version guard.

### Acceptance checklist

- Create a direct user with a team; confirm the user remains Pending Activation and no email is sent.
- Sign in with the temporary password in a private window; verify direct dashboard/admin URL access redirects to mandatory setup.
- Try mismatching and identical passwords; verify both are rejected. Set a new password, confirm account becomes Active and old password fails.
- Reset an active user with each method; verify the old session cannot access UNow even after reactivation. For a lost/expired temporary password, generate a replacement and verify the original no longer works.
- Create an invited user and complete invitation with a real email; verify the link returns to the correct environment.
- Deactivate a test user without active assignments, reactivate using both methods, and check team memberships.
- Confirm Admin-only access, existing account deletion behaviour and security audit entries. Do not use the sole production Admin for reset testing.
- Do not downgrade after temporary provisioning without a recovery plan: downgrade deactivates unfinished temporary accounts and removes the account-security audit table and session version. A downgrade must be coordinated with application rollback and session invalidation.

The Supabase Admin create/update password behaviour is based on the official [createUser](https://supabase.com/docs/reference/javascript/auth-admin-createuser), [updateUserById](https://supabase.com/docs/reference/javascript/auth-admin-updateuserbyid), and [session behaviour](https://supabase.com/docs/guides/auth/sessions) references.
