# UoM ServiceNow

Flask service-desk application for **Incident Management** and **Service Requests**, using SQLAlchemy, Supabase PostgreSQL/Auth, private Supabase Storage, and server-rendered Bootstrap/Jinja UI. This README describes the current Phase 7 project rather than the history of incremental releases.

> **Release status:** The application includes initial production hardening, but **must not be treated as production-approved** until the security, recovery, staging and operational checks below pass.

## 1. Features

- **Authentication and administration:** Supabase Auth login, invitations and password setup; Admin/Agent/Viewer roles; user and team management; multiple team memberships; 30-minute inactivity timeout.
- **Incidents:** `INC-000001` numbering, categories/subcategories, priority P1–P4, assignment and team transfers, controlled lifecycle, resolution/review/reopen/cancel actions, comments newest first, automatically generated assignment/status activity, audit history, private attachments.
- **Service Requests:** `SR-000001` numbering, separate categories, High/Medium/Low priorities, assignment, comments/activity, completion with summary, Admin cancellation. Completed/Cancelled requests are terminal; **no SLA applies**.
- **Incident SLAs:** response and resolution business-time targets, pauses, warning/breach indicators, reopening cycles, dashboard and analytics.
- **Dashboard and reports:** permission-scoped KPIs, ticket filters, recent tickets, CSV/XLSX exports, and incident SLA compliance analytics.
- **UI:** forest-green/ivory palette, dedicated Incident/Request detail pages, separate comment composer, latest-first comment cards and system activity cards. Incident SLA cards appear below Workflow Actions in full-width rows.

## 2. Prerequisites

- Python 3.11+ and a virtual environment.
- Supabase PostgreSQL database and Auth project.
- Existing `ims` schema (22 tables) with Alembic revision `0001_initial` applied.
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

The project includes `migrations/` and an initial revision `0001_initial`. The current feature releases reuse the existing 22-table schema and do not require additional migrations. Back up your code, `.env`, database and private Storage before deploying changes. Use `flask --app run.py db current` to inspect the applied revision; only run `db upgrade` after reviewing migration scripts and the target environment.

## 11. Known limitations

- No automatic background SLA warning notifications or periodic breach processing.
- No built-in distributed rate limiting; required before public deployment.
- Private attachment objects are retained after soft deletion; implement a retention/cleanup process and malware scanning policy.
- Dashboard/SLA analytics compute SLA state at request time and may need optimization for larger datasets.
- Live staging, backup restore and security acceptance testing remain necessary before production release.

---

**Documentation policy:** This is the single application README. `migrations/README` is retained as tooling documentation; previous `PHASE*_README.md` files are intentionally removed from this distribution.
