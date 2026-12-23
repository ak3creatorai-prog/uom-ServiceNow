# UoM ServiceNow

Flask service-desk application for **Incident Management**, **Service Requests** and **Change Management**, using SQLAlchemy, Supabase PostgreSQL/Auth, private Supabase Storage, and server-rendered Bootstrap/Jinja UI. This README describes the current UNow project, including dual user provisioning and Change Request Phase 6B reporting and analytics, and the updated ticket numbering format.

> **Release status:** The application includes initial production hardening, but **must not be treated as production-approved** until the security, recovery, staging and operational checks below pass.

## 1. Features

- **Authentication and administration:** Supabase Auth login, generated temporary passwords or email invitations, mandatory password setup, security audit history; Admin/Agent/Viewer roles; user and team management; multiple team memberships; 30-minute inactivity timeout.
- **Incidents:** `INC000001` numbering, categories/subcategories, priority P1–P4, assignment and team transfers, controlled lifecycle, resolution/review/reopen/cancel actions, comments newest first, automatically generated assignment/status activity, audit history, private attachments.
- **Service Requests:** `SR000001` numbering, separate categories, High/Medium/Low priorities, assignment, comments/activity, completion with summary, Admin cancellation. Completed/Cancelled requests are terminal; **no SLA applies**.
- **Change Request foundation (CR-Phase 1):** `CHG000001` numbering, common ticket extensions, configurable Change categories, environments, affected services and separate Technical/Business Approver permissions. Phase 2 provides creation, listing, details, draft assessment and risk calculation; Phase 3 adds sequential Technical and Business approvals; Phase 4 adds scheduling and calendar. Phase 5 provides execution, rollback, independent Post Implementation Review, closure, related ticket links and signed private attachments.
- **Incident SLAs:** response and resolution business-time targets, pauses, warning/breach indicators, reopening cycles, dashboard and analytics.
- **Dashboard and reports:** permission-scoped KPIs, ticket filters, recent tickets, CSV/XLSX exports, and incident SLA compliance analytics.
- **UI:** forest-green/ivory palette, dedicated Incident/Request detail pages, separate comment composer, latest-first comment cards and system activity cards. Incident SLA cards appear below Workflow Actions in full-width rows.

## 2. Prerequisites

- Python 3.11+ and a virtual environment.
- Supabase PostgreSQL database and Auth project.
- Existing `ims` schema with Alembic migrations applied. The latest revision is `0009_ticket_number_format` (38 application tables).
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
| Changes | `/changes/` |
| My Approvals | `/changes/my-approvals` |
| Change Calendar | `/changes/calendar` |
| Create Change | `/changes/new` |
| Change Configuration (Admin) | `/admin/change-configuration/` |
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

The project includes `migrations/` with revisions `0001_initial`, `0002_activation_status`, `0003_dual_user_activation`, `0004_change_request_foundation`, `0005_change_assessment`, `0006_change_approvals`, `0007_change_scheduling`, `0008_change_execution` and `0009_ticket_number_format`. Back up your code, `.env`, database and private Storage before deploying changes. Use `python -m flask --app wsgi:app db current` to inspect the applied revision; only run `db upgrade` after reviewing migration scripts and the target environment. See the Ticket Number Format update steps below.

## 11. Known limitations

- No automatic background SLA warning notifications or periodic breach processing.
- No built-in distributed rate limiting; required before public deployment.
- Private attachment objects are retained after soft deletion; implement a retention/cleanup process and malware scanning policy.
- Dashboard/SLA analytics compute SLA state at request time and may need optimization for larger datasets.
- Live staging, backup restore and security acceptance testing remain necessary before production release.

---

**Documentation policy:** This is the single application README. `migrations/README` is retained as tooling documentation; previous `PHASE*_README.md` files are intentionally removed from this distribution.


## Ticket Number Format update (migration 0009)

New tickets use six-digit minimum padding without a hyphen: `INC000001`,
`SR000001`, `CHG000001`. Each ticket type retains its own existing counter.
Existing hyphenated ticket numbers remain valid and unchanged, including audit
history and related ticket references. No data is deleted or counters reset.

If you are using the previously supplied test-data cleanup guarded for revision
`0008_change_execution`, finish that cleanup before applying this migration.
For deployment, extract the changed files over the existing project, activate
the virtual environment and review/run:

```powershell
python -m flask --app wsgi:app db current
python -m flask --app wsgi:app db upgrade
python -m flask --app wsgi:app db current
```

Expected revision: `0009_ticket_number_format (head)`. Apply the migration before
deploying the updated application to Vercel. Existing environment variables,
users, attachments, configuration and ticket counters are unchanged. A database
downgrade is blocked once any unhyphenated ticket numbers exist; do not rename
or delete tickets just to force a downgrade.

## CR-Phase 6B — Change reports, exports and advanced analytics

Historical release notes: for the current database revision, use the Ticket Number Format update above.

Apply this changed-files-only package to the accepted CR-Phase 6A project.
**No new database tables, migrations, dependencies, or environment variables.**
The expected migration remains `0008_change_execution (head)`.

### Deploy locally (Windows PowerShell)

1. Back up your local project and extract the package into its root, replacing
   matching paths. Retain `.env`, `.venv` and existing migrations.
2. Activate the virtual environment and check the existing migration revision:

```powershell
.\.venv\Scripts\Activate.ps1
python -m flask --app wsgi:app db current
python -m pytest -q
python -m flask --app wsgi:app run
```

3. From **Change Workspace → Change reports** or **Reports → Change reports**,
   open the report selector. Select a report, set filters and click Apply filters.
4. After local acceptance, commit the changed files and redeploy to Vercel.
   No new environment variables or database upgrade are necessary.

### Report options and rules

- **Current change details:** ticket fields, risk/impact assessment, plans,
  current and completion team, schedule and implementation outcome, rollback,
  review, clarification counts, implementers and related-ticket reference numbers.
  The UI previews key columns; CSV/Excel includes the full record.
- **Approval history:** all cycles, completed Technical and Business decisions,
  approver name snapshot, comments, elapsed minutes, cycle state and assessed
  snapshots. Technical duration starts at submission; Business starts at the
  Technical approval. Both approved and rejected decisions count; cycle results
  are grouped as Approved, Rejected and Other (including pending, revoked, etc.).
- **Audit history:** timestamped actor, action, previous and new snapshot values.
- **Clarification history:** original question, response, resolution and timestamps.
  Clarification corrections do not overwrite the recorded implementation outcome.
- **Analytics:** status/type/priority/risk and outcome distributions, monthly
  cohort activity, completion-team performance, Technical/Business turnaround,
  start/completion variance, duration, downtime, overruns, missed windows and rollback.
  Success rate uses successful or successful-with-issues over Closed implemented
  changes (excluding Not Implemented); rollback attempt rate uses that same
  denominator. On-time start and completion compare the exact recorded times
  with the locked confirmed schedule. Completion counts include pre-closure
  activity; unscheduled Emergency changes are excluded only from schedule-specific
  rates. No denominator displays N/A. Team metrics group by completion team.
- **Date basis:** Created, Planned, Actual or Closed. Inclusive UK calendar dates
  use a half-open UTC interval with correct daylight saving offsets. Planned uses
  the current proposal/confirmed window before start and the locked window after
  start. Actual uses start/end, or report time for an ongoing implementation.
  Window dates overlap the chosen range; adjacent windows are not overlapping.
  With no date restriction all matching changes are included. Report dates select
  a change cohort; history sections include all history for those selected changes,
  and monthly cohort activity may therefore include months outside the filter.
- All authenticated users may read all Change reports; My changes uses creator or
  current assignee. Only Admin and Agent can download CSV or Excel. Existing
  Incident/Service Request reports are unchanged. Exports preserve numeric values,
  prevent spreadsheet formula injection, include UK timestamps with explicit offsets,
  and split long snapshot fields into labelled continuation columns. Related closed
  or restricted tickets appear by reference number and relationship only.
- To keep temporary-app reports bounded, queries reject more than 10,000 matched
  source rows. Narrow filters for larger reports. Page size is 25 report rows.
- JSON endpoint: `GET /api/v1/changes/reports?kind=details`; kinds are
  `details,approvals,audit,clarifications,analytics`.
  Browser download: `GET /changes/reports/export/<kind>/<csv|xlsx>`.
  Parameters include `scope,date_basis,date_from,date_to,q,status,change_type,priority,
  risk,outcome,team,completion_team,assignee,category,environment,page`.

### Acceptance checklist

- Open each report and compare data with Change details.
- Verify current versus historical completion team, approved/rejected approval
  cycles, both approval stages and all clarification rounds.
- Check dates overlapping midnight and unscheduled Emergency changes.
- Compare current and historical reporting with locked schedule, closed-only rates
  and original implementation records.
- Download both formats and verify the filtered data, UK offsets and long text.
- Check Viewer report access and direct export denial.
- Confirm existing Incident/Service Request reporting, Change dashboard,
  workflow and branding still work.

CR-Phase 6C will deliver event-driven and application-access notifications,
scheduling reminders and notification retention. This phase does not deploy
or modify the live database.

## CR-Phase 6A — Combined dashboard, Change workspace and personal queues

Apply this changed-files-only ZIP to the accepted Phase 5 project. **No new schema,
dependencies or environment variables.** Keep your current branding, database, Auth
and Storage configuration. The expected migration head remains
`0008_change_execution (head)`.

### Deployment (Windows PowerShell)

1. Back up your working project, then extract the ZIP into its root, replacing
   matching paths (keep `.env`, `.venv` and existing migrations untouched).
2. Check that Phase 5 was applied and run locally:

```powershell
.\.venv\Scripts\Activate.ps1
python -m flask --app wsgi:app db current
python -m pytest -q
python -m flask --app wsgi:app run
```

No database upgrade is required for this phase. If the revision is older than
0008, complete the earlier approved migration instructions first. Local tests use
isolated fixtures and offline SQL generation, not your live database.
3. Open the dashboard. Select **My tickets** (default) or **All accessible tickets**,
   and choose a ticket type. Click KPI cards to inspect the matching ticket list.
   Open **Change Workspace** from the side navigation. Switch scope as needed.
4. Check **My Approvals**, **My Reviews** and **My Clarifications** using users with
   the corresponding permissions and implementation history. Open the details page
   to perform workflow actions. Viewers may read Changes but cannot approve/review.
5. After acceptance, commit the changed files to your GitHub project and redeploy
   on Vercel. No Vercel environment-variable changes are required.

### Metrics and scope

- My tickets / My changes means creator or current assignee. All accessible tickets
  keeps existing Incident and Service Request team/ownership visibility; all
  authenticated users can view all Change Requests when selecting All.
- Workspace counts and Change list KPI filters share the same predicates. All
  time-sensitive metrics are evaluated at request time, so counts may naturally
  change between requests at a scheduling boundary.
- Technical and Business queues use the existing current approval stage;
  Review uses current approver permissions and excludes the creator and every
  recorded implementer. Clarification queues are restricted to recorded implementers,
  with responded/resolved requests retained in history.
- Outcome counts include completed implementations before closure. Success rate
  = Successful + Successful with Issues / Closed implemented changes (excluding
  Not Implemented); rollback attempt rate uses the same closed denominator.
  Attempt counts and rollback results include activity prior to closure.
- On-time start = actual start at or before the locked confirmed planned start.
  Unscheduled emergencies are excluded from schedule metrics. Overrun = actual
  end after locked planned end, or unfinished implementation past that end.
  Missed window = currently Scheduled, never started, confirmed end in the past;
  On Hold is excluded. Upcoming = currently Scheduled with a confirmed start
  at or after now. The workspace lists the next ten; the KPI link shows all matches.
- Dashboard and queue pages refresh their content every 60 seconds while visible,
  except during filter editing or keyboard focus within content. Background refresh
  does not renew the existing 30-minute session inactivity timeout.

### Acceptance checklist

- Mixed ticket scopes and type filter; no unrelated Incident or Request data leak.
- Technical stage transitions to Business, then into Approved; exact KPI drill-down.
- Scheduled vs missed/overrun, early/on-time start, immutable schedule baseline.
- Review queue independence, clarification pending and responded/resolved history.
- Successful closed vs implementation complete but still in Review; empty rates N/A.
- Login, existing Incident/SR functions, branding and existing Change workflow.
- Dashboard refresh, filter retention, keyboard and mobile sidebar scrolling.

Detailed reports/exports and advanced analytics are delivered in CR-Phase 6B;
in-app notification evaluation and history remain planned for CR-Phase 6C.

## CR-Phase 5 — Implementation, rollback, independent review and closure (0008)

Apply to the accepted CR-Phase 4 release. This ZIP contains changed files only. Existing
Incident, Service Request, identity, branding, scheduling and approval workflows remain
in place; it does not include a new requirements file or any secrets.

### Deployment

1. Save a copy of your project and review the database/Storage environment. Verify
   that you are targeting the desired environment before applying any DDL.
2. Extract the changed files into the existing project, replacing matching paths.
3. Activate your virtual environment, then run the following commands in PowerShell.

```powershell
.\.venv\Scripts\Activate.ps1
python -m flask --app wsgi:app db current
python -m flask --app wsgi:app db upgrade --sql 0007_change_scheduling:0008_change_execution > migration_0008_preview.sql
python -m flask --app wsgi:app db upgrade 0008_change_execution
python -m flask --app wsgi:app db current
python -m flask --app wsgi:app run
```

The starting revision should be `0007_change_scheduling`; the final revision is
`0008_change_execution (head)`. Existing tickets remain available. Four new tables
(`change_executions`, `change_implementers`, `change_clarifications`, `change_links`)
bring the total application tables to 38. A guarded downgrade refuses to discard
execution or link history. No new environment variable is required; use the existing
Supabase URL, secret key and private attachments bucket. Deploy to Vercel after the
migration and local testing. No live Supabase connection was used for this implementation.

### Business workflow

- Normal: Scheduled → In Progress; Emergency: Approved → In Progress directly, or
  Scheduled → In Progress. Both valid approvals and an active assignee are mandatory.
  An Emergency with proposed dates confirms the existing proposal at start; without
  dates it has no schedule baseline. Earlier/later starts require a reason; a start
  within the window records variance without a reason.
- Start recalculates conflicts (including running unscheduled or overrunning changes)
  and incomplete prerequisites; a fresh, version-bound explicit acknowledgement is
  required before committing. For unscheduled emergencies "due" means overlapping the
  immediate estimated window (minimum one hour or expected downtime, whichever is
  greater). This is a temporary operational default.
- Planned dates, original assessment, approval cycle and dependency references are
  captured at start. Core fields and rescheduling are locked thereafter. Handovers
  require a reason, active assignee and no still-valid approver as assignee; all
  implementers remain in history. Admin team transfers are permitted until execution
  is submitted for review, with team attribution preserved at work completion.
- Record implementation summary, validation results, actual downtime, disruption,
  plan deviation declaration, follow-up declaration and conditional explanations.
  The supported outcome labels are Successful, Successful with Issues, Failed,
  Rolled Back and Not Implemented (the fifth label is an implementation assumption
  because the named fifth outcome was not reproduced in the approved conversation).
  Successful with Issues means the business objective was substantially achieved
  with minor issues remaining. Failed outcomes require the rollback activity to be
  recorded, including Not Possible when relevant.
- Rollback is a single attempt within In Progress. Record a reason, result
  (Successful, Failed or Not Possible) and explanation. Successful rollback leads
  to Rolled Back after completion data is saved; failed/not possible rollback requires
  Failed outcome and goes to Review. Rollback end captures the actual work end and
  team; completing the record does not inflate duration. Rolled Back requires manual
  submit to Review by current assignee, or Admin recovery with reason if the assignee
  is inactive/unavailable. No restart or reassignment in Rolled Back or Review.
- Reviewer must have active Technical or Business Approver permission and must not
  be creator or any recorded implementer. Multiple clarification requests can be
  requested, responded to by implementers, and resolved by eligible reviewers.
  No closure with unresolved clarifications. No eligible reviewer: keep in Review.
  Reviewer completes review and closes atomically, reusing review summary as closure
  summary. Closed and Cancelled changes stay read-only; new work uses a new linked
  Change Request with fresh approvals.
- Failed changes with service disruption must have a linked Incident before closure.
  Follow-up details are required for Failed, Rolled Back and Successful with Issues;
  a Related To or Follow-up Change link is required when further work is identified.
  Outstanding linked work need not be closed. Lessons learned are required for Failed
  and Rolled Back outcomes. Corrections in Review are append-only clarification
  statements, never edits of the execution baseline.
- Related ticket links use the existing ticket number, with distinct relationship
  types. Dependencies refer to Changes only; cycle detection traverses the graph
  under the existing Change transaction lock. Only Closed Successful or Successful
  with Issues changes satisfy prerequisites. In Review, recorded implementers can
  add non-dependency links during clarification; no deletion. Restricted Incident/SR
  links show only the ticket number and relationship, not title, status or a URL.
  Create a new change and link it to the original for additional implementation.

### Change attachments and evidence

Keep the existing `SUPABASE_ATTACHMENTS_BUCKET` private. In Supabase Storage settings,
set the bucket file size limit to **10 MB** and allow the required MIME types:
JPG/JPEG, PNG, PDF, TXT/LOG, DOCX and XLSX (see app/change_attachments.py).
Do not enable public reads or anonymous write policies. Browser files go directly
to a path-scoped, non-upsert signed upload URL. Flask then validates the
actor/version/path-bound receipt (15-minute finalisation window), reads a bounded
amount of the private object, checks declared size and file signatures, creates
metadata and writes activity/audit entries only after successful validation.
Downloads use 60-second signed URLs after authenticated ticket access checks.
Ordinary attachment count is limited to five active files; five additional
clarification evidence files are allowed from recorded implementers while an
unresolved clarification exists. Evidence cannot be removed. Ordinary files are
soft-deleted and keep audit history. Pending Approval, Rolled Back and terminal
transactions cannot upload. The bucket's own limit is important because a direct
upload sends bytes to Supabase before Flask finalises them.

Storage signing follows the official REST upload flow described at
https://supabase.com/docs/guides/storage/uploads/standard-uploads and the signed
download flow at https://supabase.com/docs/guides/storage/serving/downloads.
Local tests mock Storage; verify actual browser CORS, signed upload response and
download with the private bucket before production use, including a 5–10 MB document.
The maximum upload URL lifetime is controlled by Supabase; abandoned or rejected
uploads may leave private orphan objects. Manually review orphaned objects under
`changes/` after the signed URLs expire; do not delete files with matching
`ims.ticket_attachments.storage_path` records. No scheduler, orphan cleanup service,
malware scanning or backup automation is included in this temporary application.

### API additions

Use the existing authenticated CSRF-protected endpoints and optimistic
`expectedVersion` on every mutation:

- POST /api/v1/changes/{id}/actions — START_IMPLEMENTATION (reason when outside
  window; conflictToken on acknowledgement), START_ROLLBACK (reason),
  FINISH_ROLLBACK (rollbackResult, reason), COMPLETE_IMPLEMENTATION (outcome,
  completionSummary, validationSummary, actualDowntimeMinutes, serviceDisruption,
  planDeviated, followUpRequired, downtimeExplanation, deviationExplanation,
  followUpDetails, lessonsLearned), SUBMIT_REVIEW, RECOVER_REVIEW (reason),
  REQUEST_CLARIFICATION (reason), RESPOND_CLARIFICATION / RESOLVE_CLARIFICATION
  (clarificationId, reason), CLOSE_CHANGE (reviewSummary, reviewFindings,
  reviewRecommendations).
- POST /api/v1/changes/{id}/assign — optional handoverReason required on actual
  implementation reassignment.
- POST /api/v1/changes/{id}/links — relatedTicketNumber, relationship; or removeLinkId.
- POST /api/v1/changes/{id}/attachments/begin — filename, sizeBytes; returns signed
  upload URL, content type and receipt. PUT bytes directly to uploadUrl.
- POST /api/v1/changes/{id}/attachments/finalize — receipt and expectedVersion.
  Download/remove use authenticated Change page routes. The secret key stays server-side.
- GET /api/v1/changes/{id} exposes execution, implementers, clarification history,
  closure blockers, related ticket references and attachment metadata. Start
  conflicts use the existing HTTP 409 conflictToken acknowledgement pattern.

### Acceptance checklist

- Normal scheduled start, Emergency direct start with/without proposed dates;
  verify actual timing, warning acknowledgement, locked core fields and schedule.
- Confirm incomplete dependencies require acknowledgement; prevent circular links.
- Verify unauthorized start/cancellation/revocation/edit are blocked after start.
- Record successful implementation, with zero downtime; try missing explanations
  and invalid downtime. Hand over and confirm both implementers cannot review.
- Successful rollback, failed rollback, Not Possible; no repeat rollback; manual
  review submission and Admin recovery for an inactive assignee.
- Failed disruption requires linked Incident; follow-up and lessons requirements.
  Review requires independent approver, accepts clarification rounds and blocks
  closure while unresolved. Confirm no reopen, reassignment or team transfer in Review.
- Exercise attachments, five ordinary plus five evidence limit, private signed
  download and denied removal of evidence; verify 5–10 MB file upload on Vercel.
- Verify old tickets, login, branding, Incident, SR, approval and calendar functions.

Tests use isolated SQLite fixtures (PostgreSQL syntax analogues) plus offline SQL
executed in PGlite; no live Supabase or Vercel. Phase 6 remains responsible for
combined reporting, My Reviews / My Clarifications queues, schedule reminders,
overrun and availability notifications, and operational/performance analytics.
The execution card already shows an overdue indicator. Concurrency and real
Storage/Vercel integration require acceptance testing.

## CR-Phase 4 — Implementation planning and scheduling (0007) (historical release instructions)

### Business rules

- Admin, creator or current assignee confirms a schedule after both approvals.
  Normal Changes retain their assessed proposed dates; Emergency Changes may
  remain Approved without dates until execution in Phase 5, or confirm dates now.
  Confirm/reschedule requires a valid future start and end, end after start, and
  expected downtime within the proposed duration. All days/hours are permitted.
  Native date/time controls resolve UK time with explicit GMT/BST choice during
  ambiguous autumn times; UTC storage. Invalid or nonexistent local times rejected.
- Confirmation creates a new confirmed revision, superseding the original
  tentative proposal without changing its dates. Rescheduling creates a new
  confirmed revision; a changed window and mandatory reason are required.
  Existing approvals remain valid. Changing proposed dates on confirmation
  also requires a reason; first confirmation of an unchanged proposal does not.
- Conflict detection uses overlapping half-open windows [start,end). A common
  owning team, common assignee, OR at least one shared affected service in the
  same environment creates a warning. Adjacent windows are not conflicts.
  Confirmed Scheduled, In Progress and On Hold (previously Scheduled) windows
  reserve their time. Tentative, cancelled/closed and other held changes do not.
- Confirmation/rescheduling, scheduled core/assessment edits, assignment/team
  changes and resume from a scheduled hold recalculate conflicts. An exact
  conflict acknowledgement is required before saving if warnings exist; the
  server rechecks the conflict list on retry. If the set changes, a fresh
  acknowledgement is required. The failed update is rolled back and the browser
  preserves submitted fields on the acknowledgement page. Actor, time, action
  and overlapping ticket/revision/reason details are recorded separately.
  PostgreSQL transaction advisory lock serializes Change schedule-affecting
  mutations before ticket row locks to prevent concurrent reservation checks
  from both ignoring each other. This intentionally serializes all existing
  Change mutations for the small-team deployment; not a load-tested design.
- Hold from Assessment, Approved or Scheduled with a mandatory reason (additional
  explicit choice for auditability). Resume returns to previous status. Only
  previously Scheduled holds retain a confirmed reservation. Resume from scheduled
  hold rechecks conflicts; if the window has expired, reschedule while held and
  then resume. Rescheduling while held keeps the ticket On Hold.
- Approved/scheduled/held-approved core and assessment changes retain approvals
  except Change type changes, which invalidate approval and release a confirmed
  reservation, retaining dates as a fresh proposal. Approver revocation while
  scheduled/held moves directly to Assessment and releases confirmed reservation.
  Admin cancellation releases the schedule and ends the approval cycle. Valid prior
  approvers cannot be assigned to an approved/scheduled change.
- Calendar: week, month and list views (list covers selected month), all authenticated
  users, UK local time, tentative/active/historical distinction, date navigation,
  multiple-day spans and detail links. Current planned windows only; superseded
  revisions remain available on the Change details page. CSV/XLSX for Admin/Agent;
  Viewers read-only. Calendar exports reflect the selected period, use explicit UK
  offsets, and guard spreadsheet formula injection.

### Database migration and deployment

0007 adds hold_previous_status and hold_reason to change_details, and the
append-only application table change_schedule_acknowledgements (34 ims tables
total). Existing schedule and approval tables are reused. No live data is rewritten,
no new environment variables or dependencies are needed.

1. Back up the project, database and .env. Extract the changed-files ZIP into the
   accepted Phase 3 project. Use a staging database for acceptance if available.
2. Activate your environment, inspect and preview:

   ```powershell
   .\.venv\Scripts\Activate.ps1
   python -m flask --app wsgi:app db current
   python -m flask --app wsgi:app db upgrade --sql 0006_change_approvals:0007_change_scheduling > migration_0007_preview.sql
   ```

   Expected previous revision: 0006_change_approvals. Verify target and apply:

   ```powershell
   python -m flask --app wsgi:app db upgrade 0007_change_scheduling
   python -m flask --app wsgi:app db current
   python -m flask --app wsgi:app run
   ```

   Expected head: 0007_change_scheduling, 34 base tables in ims. Do not downgrade
   with scheduling history; guard rejects data loss. After local/staging acceptance,
   deploy through GitHub/Vercel following the existing process.

### API

POST /api/v1/changes/{id}/actions supports CONFIRM_SCHEDULE, RESCHEDULE, HOLD,
RESUME. Supply expectedVersion, action, optional plannedStartAt/plannedEndAt (UK
ISO with explicit offset; omitted confirmation uses current proposal), reason
(mandatory for changed/rescheduled dates and hold), and conflictToken on retry.
A warning returns HTTP 409 with data.conflicts and data.conflictToken. Repeat the
same payload plus returned token to acknowledge; server recomputes conflicts and
may return a new warning. Core PATCH, assessment PATCH, assign and transfer-team
also accept conflictToken on conflict retry. CSRF and expectedVersion remain
mandatory. GET detail returns scheduleHistory and scheduleAcknowledgements.
GET /api/v1/changes/calendar?view=week|month|list&date=YYYY-MM-DD returns the
selected overlapping windows. Browser calendar exports: /changes/calendar/export/csv
or /changes/calendar/export/xlsx with the same query parameters.

### Acceptance checklist

- [ ] Verify 0007 head and 34 base tables; existing auth, Incident, Request and Change approval flows.
- [ ] Confirm a valid approved Normal and Emergency Change; reject past/invalid dates, excessive downtime.
- [ ] Verify optional unscheduled Emergency remains Approved.
- [ ] Verify overlapping same service/environment, team or assignee warns; adjacent windows do not.
- [ ] Review and acknowledge conflicts; verify exact history and fresh acknowledgement on edit/reschedule/resume.
- [ ] Reschedule with mandatory reason; prior revisions remain, approvals retained.
- [ ] Hold from Assessment, Approved and Scheduled; resume to previous status.
- [ ] Verify scheduled hold retains reservation; expired scheduled hold requires reschedule before resume.
- [ ] Verify scheduled edit, assignment/transfer, type change, revocation and cancellation restrictions.
- [ ] Test weekly/monthly/list calendar, UK times, cross-date windows, permissions and CSV/Excel exports.
- [ ] Confirm no implementation start/end actions yet.

Test: python -m pytest -q. The isolated PostgreSQL migration test
tests/test_cr4_migration.mjs uses PGlite in a scratch Node project with six offline
SQL files: base to 0003, 0003:0004, 0004:0005, 0005:0006, 0006:0007 and 0007:0006.
Live Supabase, full browser and concurrent PostgreSQL load tests remain unverified.
Actual implementation start (including direct Emergency start, timing and dependency
warnings, final confirmed schedule baseline), implementation completion/overruns,
rollback, review, attachments and relationships, reminders/missed-window notifications
and Change analytics are deferred to the corresponding later phases. No scheduler
added. Calendar export was delivered early as a small part of the approved reporting scope.

---

## CR-Phase 3 — Technical and Business approval workflow (0006) (historical release instructions)

### Scope and business rules

Both Normal and Emergency Changes require Technical approval followed by Business
approval, by two different active Admin/Agent users holding the respective permission.
Neither creator nor current assignee can approve or reject. Approvers are global;
team membership is not a prerequisite. Admin does not bypass the permission or
independence rules. Permissions are configured through the existing Change Config
and user management functionality.

- Submit from Assessment only, by Admin, creator or assignee. Complete assessment,
  active assignee and two independently eligible approvers are required. Normal
  dates are mandatory, Emergency dates optional. Draft failure is non-destructive.
- Pending Approval locks core and assessment fields. Technical approval leaves the
  ticket in Pending Approval, at the Business stage. Business approval moves to
  Approved. Comments remain available to staff.
- Rejection by the current-stage eligible approver returns to Assessment and ends
  the cycle. Existing decisions remain in the history, but are no longer valid.
  Submission creates a new numbered cycle, starting at Technical.
- Admin, creator or assignee can withdraw a pending cycle to Assessment. The original
  approving user can revoke their valid approval before implementation, even if their
  approval permission was subsequently removed (they must still be active staff).
  Revocation returns to Assessment and invalidates the cycle. Mandatory reasons
  are used for withdrawal, cancellation and revocation. Approve and Reject require comments.
- Pending or Approved assignment requires an active staff assignee. A valid previous
  approver cannot become the assignee. Pending reassignment is blocked if no
  independent approval path remains; existing valid approvals are not invalidated.
  Admin team transfer remains available. The current stage uses live permissions;
  removal or deactivation does not erase past decisions. Missing eligibility is
  displayed as a workflow blocker; one-time notifications are deferred to notification phase.
- Approved core and assessment edits retain approvals, are prominently flagged in
  audit history and enforce complete assessment (including mitigation on increased risk).
  A Change type edit ends the cycle, returns to Assessment and requires fresh approvals.
- Admin cancellation before implementation invalidates the approval cycle and retains
  history; the reason is mandatory. Proposed dates are retained on rejection, withdrawal,
  revocation or type change, and require later scheduling confirmation.
- My Approvals is a dedicated queue: Emergency first, then priority, then current
  cycle submission time. Queue links to details, never offers direct approval buttons.
- The original approval snapshots, decision/comment, approver identity and timestamps
  remain stored. Each decision has a snapshot of the assessed fields. Lifecycle events
  appear in the shared comments/audit stream. No SLA applies.

### Database and deployment

Migration 0006 adds two application tables: `ims.change_approval_cycles` and
`ims.change_approval_decisions`. The active-cycle partial unique index prevents
duplicate current cycles; stage and approver uniqueness on each cycle protect
independence. There are 33 application tables after upgrade. Parent ticket row
locks and expectedVersion validation serialize workflow actions and reject retries
against stale records. No new environment variables or dependencies are needed.

1. Back up the code/configuration/database; retain the existing .env.
   Extract the changed-files ZIP into the Phase 2 project root, including the
   accepted assessment UI fix. Test in staging before production deployment.
2. Activate the virtual environment, verify the current revision, then preview:

   ```powershell
   .\.venv\Scripts\Activate.ps1
   python -m flask --app wsgi:app db current
   python -m flask --app wsgi:app db upgrade --sql 0005_change_assessment:0006_change_approvals > migration_0006_preview.sql
   ```

   Expected current revision: 0005_change_assessment. Review the SQL and confirm
   the intended database before applying.

   ```powershell
   python -m flask --app wsgi:app db upgrade 0006_change_approvals
   python -m flask --app wsgi:app db current
   python -m flask --app wsgi:app run
   ```

   Expected head: 0006_change_approvals. Existing Change drafts remain unchanged.
   Do not downgrade once approval history exists: the migration refuses data loss.
3. Configure at least two eligible distinct approvers. Run the acceptance checklist,
   then push changed files to GitHub and deploy via Vercel after the target migration.

### API

Existing POST /api/v1/changes/{id}/actions supports SUBMIT_APPROVAL, APPROVE, REJECT,
WITHDRAW_APPROVAL, REVOKE_APPROVAL and CANCEL. The JSON payload is action,
expectedVersion, and reason (decision comments or mandatory reason when applicable).
The current approval stage is inferred on the server, never accepted from the client.
All writes require the existing CSRF token and authenticated active identity.
GET /api/v1/changes/{id}/approvals returns cycle history, decision snapshots,
stage and blockers. GET /api/v1/changes/my-approvals returns the eligible queue.
Details and available-actions responses include an approval object.
No approval records are overwritten by later edits.

### Acceptance checklist

- [ ] Migration 0006 current and 33 ims tables; existing Incident, Request and Change screens working.
- [ ] Grant Technical and Business permissions to separate active users.
- [ ] Submit a complete Normal and Emergency Change; incomplete and insufficient-approver cases blocked.
- [ ] Verify creator/assignee self-approval blocked, Admin without permission blocked, Viewer read-only.
- [ ] Verify Technical precedes Business and a dual-permission user cannot approve both.
- [ ] Verify mandatory comments, stale-version handling, no duplicate decision and stage-specific My Approvals.
- [ ] Verify Emergency-first queue priority; pending fields locked.
- [ ] Reject or withdraw to Assessment and submit a fresh cycle; revoke an approved decision before implementation.
- [ ] Verify assignment blocks a valid approver and preserves an independent path.
- [ ] Verify approved edits retain decisions, risk increase enforces mitigation, type change invalidates approvals.
- [ ] Verify Admin cancellation, old decision snapshots, audit history and read-only terminal status.

Test locally using `python -m pytest -q`. The optional isolated PostgreSQL-engine
test `tests/test_cr3_migration.mjs` uses PGlite in a scratch Node project with five
offline SQL files: base through 0003, 0003:0004, 0004:0005, 0005:0006 and 0006:0005.
Actual live Supabase testing, browser acceptance and concurrent PostgreSQL load
testing remain outstanding. Schedule confirmation, hold/resume, implementation,
rollback, Review, related tickets, attachments, Change reports and notifications
remain subsequent phases; Phase 3 does not execute these workflow actions.

---

## CR-Phase 2 — Change creation and assessment (0005) (historical release instructions)

### What's included

- Create Normal or Emergency Changes (Normal and Medium defaults), own team and
  required active Change category/environment; optional subcategory and assignee.
- Global read visibility for authenticated Admins, Agents and Viewers, filtered/paginated
  Change list, details screen, My changes filter; Admin/Agent creation, Admin/creator/current
  assignee core editing, Agent/Admin assignment, Admin-only ownership transfer.
- Draft workflow: New → Assessment; Admin-only cancellation from either state with
  reason; Cancelled records read-only. No approval actions are exposed yet.
- Draft assessment with affected service catalogue, business justification, implementation,
  test and rollback plans/criteria, impact, complexity, downtime, mitigation, communication
  plan, assessment notes, and optional proposed implementation dates. Drafts can be incomplete;
  readiness flags missing required data (including assignment, affected service, Normal dates,
  mitigation for High/Critical, and communication plan when downtime > 0).
- Risk is derived on the server and previewed in the browser. Input scale Low/Medium/High;
  output scale Low/Medium/High/Critical.

| Technical risk / Business impact | Low | Medium | High |
|---|---|---|---|
| Low | Low | Low | Medium |
| Medium | Low | Medium | High |
| High | Medium | High | Critical |

- The assessment form uses native date-and-time pickers with automatic UK GMT/BST offsets.
  Choose GMT or BST explicitly for an ambiguous autumn time; a nonexistent spring time is rejected.
  Failed editable assessment saves retain the submitted values and keep the stored record unchanged.
  A stale-version conflict retains the unsaved values but requires comparison with the latest record.
  The JSON API still accepts UK local ISO 8601 with explicit offset, e.g.
  `2027-01-15T09:00+00:00`; UTC storage. Nonexistent times or incorrect offsets
  rejected, ambiguous autumn times require explicit offset, end must be after start,
  downtime cannot exceed planned duration. Dates remain tentative, not scheduling
  confirmation; future-window and conflict checking belongs to scheduling phase.
- Each new/revised proposal gets a separate row; change/clear requires a reason;
  previous date values remain intact. Active selections can be retained after retirement;
  inactive master values cannot be newly selected.
- Shared ticket number counter, status/assignment/team history, field-level audit values,
  newest-first comments and automatic activity. Mutations require CSRF and expected
  ticket version; stale updates rejected. Create uses actor-scoped idempotency key
  to prevent duplicates. Key rows have a seven-day expiry marker, retained until a later
  retention mechanism is implemented (no scheduler in this phase).
- Changes appear in navigation and combined overview counts/charts/recent ticket links.
  Existing reports/exports intentionally remain Incident and Service Request-only;
  Change reporting, full combined filtering, queues and notifications come later.

### Migration and deployment

Two approved later-design tables are introduced early to support Phase 2:
`ims.change_schedule_revisions` (proposed window history) and
`ims.change_action_requests` (create deduplication). The migration also adds a
same-ticket foreign key from `change_details.current_schedule_revision_id`. No
existing Incident or Service Request rows are rewritten. No new Python packages,
configuration variables, Auth or Storage changes.

1. Back up the Phase 1 project, database and existing .env. Extract the changed-files
   ZIP into the project root, preserving paths. Do not overwrite .env or regenerate
   migrations. Review on a staging copy first.
2. Activate the environment, check current revision, and generate an offline preview:

   ```powershell
   .\.venv\Scripts\Activate.ps1
   python -m flask --app wsgi:app db current
   python -m flask --app wsgi:app db upgrade --sql 0004_change_request_foundation:0005_change_assessment > migration_0005_preview.sql
   ```

   The expected pre-update revision is 0004. Review the SQL (two new tables, one
   new column, constraints/index/privilege changes). Confirm the target database.
3. Apply to the intended database **only when ready**, then check the result:

   ```powershell
   python -m flask --app wsgi:app db upgrade 0005_change_assessment
   python -m flask --app wsgi:app db current
   python -m flask --app wsgi:app routes
   python -m flask --app wsgi:app run
   ```

   Expected: `0005_change_assessment (head)`; 31 base application tables in ims.
   Test the new pages on localhost with the correct environment before pushing the
   changed files to GitHub/Vercel. Migrate the intended production DB before promoting
   the new application version. Do not commit credentials or migration preview files.
   Downgrade refuses if any Change details or newly introduced records exist; preserve
   data with a forward migration rather than deleting operational records.

### API (authenticated; JSON responses use existing status/statusCode/message/data envelope)

| Method | Path | Purpose |
|---|---|---|
| GET | /api/v1/changes | List, page, q/status/changeType/priority/risk/team/assignee/category/environment/scope=my filters |
| POST | /api/v1/changes | Create (Idempotency-Key header required) |
| GET | /api/v1/changes/{id} | Details, assessment readiness, actions and proposed schedule history |
| PATCH | /api/v1/changes/{id} | Edit core fields |
| PATCH | /api/v1/changes/{id}/assessment | Save draft assessment |
| POST | /api/v1/changes/{id}/assign | Set assigneeId (null unassigns draft) |
| POST | /api/v1/changes/{id}/transfer-team | Set owningTeamId |
| POST | /api/v1/changes/{id}/actions | START_ASSESSMENT or CANCEL (reason required) |
| POST | /api/v1/changes/{id}/comments | Add commentText |
| GET | /api/v1/changes/{id}/activity | Comments and audit history |
| GET | /api/v1/changes/{id}/available-actions | Permissions and readiness |

Mutations require X-CSRF-Token matching the Flask session and expectedVersion
(integer) on all updates. Creation fields: title, description, categoryId,
environmentId, owningTeamId, optional subcategoryId, assigneeId, priority and changeType.
Risk is output-only. Assessment keys: businessJustification, technicalRisk, businessImpact,
implementationComplexity, implementationPlan, testPlan, rollbackPlan, rollbackCriteria,
riskMitigationPlan, communicationPlan, assessmentNotes, expectedDowntimeMinutes,
affectedServiceIds, plannedStartAt, plannedEndAt, scheduleReason, expectedVersion.
Partial API updates retain unspecified fields; HTML assessment saves the displayed form.
Errors include 400 invalid input/CSRF, 401 unauthenticated, 403 denied, 404 missing
record, 409 stale/conflicting action, 422 validation. An identical create request
with the same key returns the original record response (HTTP 200).

### Acceptance checklist

- [ ] Verify 0005 head and 31 tables; existing incidents, requests, authentication,
  configuration and branding still work.
- [ ] Create Normal unassigned and Emergency assigned; CHG numbering independent,
  defaults correct, category/environment mandatory, inactive choices unavailable.
- [ ] List/search/filter across teams; Viewer can view but not change; creator/assignee
  edit; another Agent cannot edit until assigned; only Admin transfers team/cancels.
- [ ] Start Assessment and save incomplete fields; readiness explains omissions.
- [ ] Test nine matrix combinations, verify persisted server result and risk mitigation
  requirement, downtime zero, invalid negative downtime, date pair and UK DST errors.
- [ ] Verify planned-window versions, mandatory revision reason, date history and audit.
- [ ] Verify duplicate submission, stale updates, comments newest first, assignment/team
  activity, cancellation reason and read-only cancelled records.
- [ ] Check dashboard link and existing Incident/SR reports/exports.
- [ ] Verify Phase 3 approval actions are unavailable; no SLA for Changes.

Local tests: use `python -m pytest -q`. The optional PostgreSQL-engine test
`tests/test_cr2_migration.mjs` uses PGlite in a separate scratch Node project.
Pass four generated offline SQL files: base upgrade to 0003, 0003:0004,
0004:0005, and 0005:0004 downgrade. No live Supabase connection is required.
Staging browser, Postgres concurrent load and Supabase deployment acceptance are
still required. Existing approval permissions remain configurable but are not yet
executed. Related tickets, attachments, approval, scheduling confirmation, implementation,
rollback, review, and Change analytics/notifications are subsequent phases.

---

## CR-Phase 1 — Change Request Foundation (0004)

**Scope:** six new tables in the existing `ims` schema, type-specific Change
constraints, independent CHG numbering, Admin configuration for Change categories,
subcategories, environments and affected services, and separate Technical/Business
Approver permissions with grant/revoke history. Change creation, assessment execution,
approvals, calendar, implementation, rollback and closure are deliberately deferred.
No additional runtime dependencies, credentials, Auth accounts or Storage buckets are needed.

### Historical Phase 1 installation instructions (already completed for Phase 2)

1. Use the latest UNow code with the dual-activation update (0003). Keep a copy
   of your project and preserve the existing `.env`, secret keys, logo and static assets.
   Extract the ZIP into the **project root**, retaining relative paths and replacing
   only files included. Do not delete other files or run `flask db init`.
2. Activate the existing virtual environment. Confirm the intended target database
   without printing its connection string. On a disposable/staging database first:

   ```powershell
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   python -m flask --app wsgi:app db current
   python -m flask --app wsgi:app db upgrade --sql 0003_dual_user_activation:0004_change_request_foundation > migration_0004_preview.sql
   ```

   Expected starting revision: `0003_dual_user_activation`. The SQL preview is
   offline; `db current` connects to the configured database. If the version differs,
   stop and investigate. Do not stamp an unknown database or regenerate migrations.
3. Inspect the migration SQL, then on the intended staging database:

   ```powershell
   python -m flask --app wsgi:app db upgrade 0004_change_request_foundation
   python -m flask --app wsgi:app db current
   python -m pytest -q
   python -m flask --app wsgi:app run
   ```

   Expected revision: `0004_change_request_foundation (head)`. The expected
   application table count is 29 if the preceding database had 23. The new user
   directory and configuration screens require the migration, so apply it before
   deploying this code. Existing INC and SR counters are preserved.
4. Open **Administration → Change Configuration**, create your own Change
   categories/subcategories, environments and affected services. Master catalogues
   start empty. Use **Users → Manage user → Change approval permissions**, save
   permissions separately from account access, and check Permission history.
   Viewer users cannot hold these permissions; role demotion revokes them with audit.
   Deactivation preserves grants but disables their use. Normal user deletion remains
   more conservative than deactivation and blocks active assigned records.
5. Check existing incidents, service requests, auth/activation, comments,
   attachments, dashboards and reports on staging; capture any errors.
   After acceptance, take a recoverable snapshot/copy where practical, apply
   migration 0004 to the intended production database, commit the changed source
   and deploy to Vercel. Do not commit .env, migration preview, databases, secret
   keys, node_modules or temporary test artefacts.

New tables: `user_permissions`, `user_permission_history`,
`change_environments`, `change_services`, `change_details`,
`change_affected_services`. The scheduling revision FK will be added later.
Downgrade 0004 is allowed only while the new tables and Change records are
empty (other than the initial CHG counter); it deliberately refuses to erase
configuration, permission history, counters in use or tickets. Prefer a
forward corrective migration after use. Do not use downgrade in production
as an ordinary rollback strategy.

### Test evidence for this package

- **43 Python tests passed**, including 14 existing tests adapted only where
  the expected schema/fixtures changed and 29 new tests. The tests exercise
  actual Flask config routes, permission changes/history, isolated SQLite
  constraints, legacy ticket constraint checks and existing mocked Auth flows.
  Two existing dependency deprecation warnings were reported.
- Generated PostgreSQL upgrade and downgrade SQL from the actual migration
  chain was executed with an in-process PostgreSQL engine (PGlite 0.6.4, WASM),
  no external connection. All four checks passed: upgrade from 23 to 29
  tables with legacy ticket rows/counters and direct API-role privileges
  preserved; empty downgrade/re-upgrade; actual PostgreSQL type/foreign-key/
  lifecycle checks; refusal to downgrade with populated Change data.
- A native disposable PostgreSQL server could not start in the authoring
  sandbox because socket creation is prohibited. PGlite executed real
  PostgreSQL SQL but does not verify native server concurrency, the Supabase
  pooler or production privileges. SQLite constraint tests are supplemental
  (PostgreSQL regex syntax adapted for the fixture). Full manual end-to-end
  Incident/Request workflows and real Supabase login/email/storage still
  require staging acceptance. No live Supabase access was attempted.

To reproduce the optional PostgreSQL-engine test without database connections,
generate the three SQL files offline using a dummy PostgreSQL URI, and run
`tests/test_cr1_migration.mjs` from a temporary Node directory with
`@electric-sql/pglite@0.6.4` installed. Arguments: base SQL (upgrade from base
to 0003), SQL for 0003:0004 upgrade, and SQL for 0004:0003 downgrade, in that order.
Do not install the optional Node package into the production Flask application.

## Historical dual user provisioning update (0003)

This section documents the previous release, not the latest migration. For the current release use the CR-Phase 6B instructions above.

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
   python -m flask --app wsgi:app db upgrade 0003_dual_user_activation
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
