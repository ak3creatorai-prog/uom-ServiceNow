"""Phase 3A incident list, creation and read-only detail foundation.

Lifecycle transitions, comments, attachments and SLA calculations are intentionally
not included in this increment.
"""
from uuid import UUID
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy import select, or_, text, func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from .auth import login_required, csrf_check
from .extensions import db
from .ticket_numbers import format_ticket_number
from .models.identity import AppUser, Team, UserTeam
from .models.catalog import TicketCategory, TicketSubcategory, TicketNumberCounter
from .models.ticket import Ticket
from .models.base import utcnow
from .models.history import TicketAuditLog, TicketStatusHistory, TicketAssignmentHistory, TicketTeamHistory, TicketComment, TicketAttachment

incident_bp = Blueprint("incidents", __name__, url_prefix="/incidents")

def _uuid(value):
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        abort(400, "Invalid identifier")

def _visible_filter(user):
    if user.role == "ADMIN":
        return True
    member_teams = select(UserTeam.team_id).where(UserTeam.user_id == user.id)
    return or_(Ticket.created_by == user.id, Ticket.assignee_id == user.id,
               Ticket.owning_team_id.in_(member_teams))

def _lookup_data():
    categories = db.session.execute(select(TicketCategory).where(
        TicketCategory.ticket_type == "INCIDENT", TicketCategory.is_active.is_(True)
    ).order_by(TicketCategory.name)).scalars().all()
    subcategories = db.session.execute(select(TicketSubcategory).where(
        TicketSubcategory.is_active.is_(True),
        TicketSubcategory.category_id.in_([c.id for c in categories])
    ).order_by(TicketSubcategory.name)).scalars().all() if categories else []
    teams = db.session.execute(select(Team).where(Team.is_active.is_(True)).order_by(Team.name)).scalars().all()
    users = db.session.execute(select(AppUser).where(AppUser.is_active.is_(True)).order_by(AppUser.display_name)).scalars().all()
    return categories, subcategories, teams, users

@incident_bp.get("/")
@login_required
def index():
    user = g.current_user
    query = select(Ticket).where(Ticket.ticket_type == "INCIDENT", _visible_filter(user))
    term = request.args.get("q", "").strip()[:100]
    if term:
        query = query.where(or_(Ticket.ticket_number.ilike(f"%{term}%"), Ticket.title.ilike(f"%{term}%")))
    status = request.args.get("status", "")
    if status in ("NEW", "ASSIGNED", "IN_PROGRESS", "PENDING_INFORMATION", "ON_HOLD", "RESOLVED", "REVIEW", "CLOSED", "CANCELLED"):
        query = query.where(Ticket.status == status)
    priority = request.args.get("priority", "")
    if priority in ("P1", "P2", "P3", "P4"):
        query = query.where(Ticket.priority_code == priority)
    page = max(1, min(request.args.get("page", 1, type=int), 100000))
    records = db.paginate(query.order_by(Ticket.created_at.desc()), page=page, per_page=20, error_out=False)
    team_ids = {t.owning_team_id for t in records.items}
    user_ids = {t.assignee_id for t in records.items if t.assignee_id}
    teams = {t.id: t.name for t in db.session.execute(select(Team).where(Team.id.in_(team_ids))).scalars()}
    users = {u.id: u.display_name for u in db.session.execute(select(AppUser).where(AppUser.id.in_(user_ids))).scalars()}
    return render_template("incidents/list.html", records=records, teams=teams, users=users, term=term, status=status, priority=priority)

@incident_bp.route("/new", methods=["GET", "POST"])
@login_required
def create():
    if g.current_user.role == "VIEWER":
        abort(403)
    categories, subcategories, teams, users = _lookup_data()
    if request.method == "GET":
        return render_template("incidents/create.html", categories=categories, subcategories=subcategories, teams=teams, users=users)
    csrf_check()
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    priority = request.form.get("priority", "P3")
    environment = request.form.get("environment", "").strip()
    category_id = _uuid(request.form.get("category_id"))
    team_id = _uuid(request.form.get("owning_team_id"))
    subcategory_raw = request.form.get("subcategory_id", "").strip()
    assignee_raw = request.form.get("assignee_id", "").strip()
    subcategory_id = _uuid(subcategory_raw) if subcategory_raw else None
    assignee_id = _uuid(assignee_raw) if assignee_raw else None
    if not (1 <= len(title) <= 250 and 1 <= len(description) <= 20000 and
            len(environment) <= 100 and priority in ("P1", "P2", "P3", "P4")):
        flash("Please enter a valid title, description and priority.", "danger")
        return render_template("incidents/create.html", categories=categories, subcategories=subcategories, teams=teams, users=users), 400
    category = db.session.get(TicketCategory, category_id)
    team = db.session.get(Team, team_id)
    if not category or category.ticket_type != "INCIDENT" or not category.is_active or not team or not team.is_active:
        abort(400, "Select an active incident category and owning team.")
    if subcategory_id:
        subcategory = db.session.get(TicketSubcategory, subcategory_id)
        if not subcategory or not subcategory.is_active or subcategory.category_id != category_id:
            abort(400, "Subcategory does not belong to the selected category.")
    assignee = db.session.get(AppUser, assignee_id) if assignee_id else None
    if assignee_id and (not assignee or not assignee.is_active or assignee.role == "VIEWER"):
        abort(400, "Assignee must be an active user.")
    # Agents can create tickets for teams they belong to; Admins can select any active team.
    if g.current_user.role != "ADMIN" and not db.session.get(UserTeam, (g.current_user.id, team_id)):
        abort(403, "You must belong to the owning team.")
    try:
        # Atomic UPSERT allocation avoids duplicate ticket numbers under concurrency.
        db.session.execute(
            text("""
                INSERT INTO ims.ticket_number_counters (ticket_type, last_number)
                VALUES ('INCIDENT', 1)
                ON CONFLICT (ticket_type) DO UPDATE
                SET last_number = ims.ticket_number_counters.last_number + 1
            """)
        )
        number = db.session.execute(
            select(TicketNumberCounter.last_number).where(TicketNumberCounter.ticket_type == "INCIDENT")
        ).scalar_one()
        ticket = Ticket(ticket_number=format_ticket_number("INCIDENT", number), ticket_type="INCIDENT", title=title,
                        description=description, priority_code=priority, status="ASSIGNED" if assignee_id else "NEW",
                        category_id=category_id, subcategory_id=subcategory_id, environment=environment or None,
                        owning_team_id=team_id, assignee_id=assignee_id, created_by=g.current_user.id)
        db.session.add(ticket)
        db.session.flush()
        db.session.add(TicketStatusHistory(ticket_id=ticket.id, from_status=None, to_status=ticket.status,
                                           actor_id=g.current_user.id, reason="Incident created"))
        db.session.add(TicketTeamHistory(ticket_id=ticket.id, old_team_id=None,
                                         new_team_id=team_id, actor_id=g.current_user.id))
        if assignee_id:
            db.session.add(TicketAssignmentHistory(ticket_id=ticket.id, old_assignee_id=None,
                                                    new_assignee_id=assignee_id, actor_id=g.current_user.id))
        db.session.add(TicketAuditLog(ticket_id=ticket.id, actor_id=g.current_user.id,
                                      action="INCIDENT_CREATED", new_values={
                                          "ticket_number": ticket.ticket_number, "status": ticket.status,
                                          "priority_code": priority, "category_id": str(category_id),
                                          "owning_team_id": str(team_id), "assignee_id": str(assignee_id) if assignee_id else None}))
        from .sla_engine import initialize
        initialize(ticket)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        flash("Unable to save the incident. Please try again.", "danger")
        return render_template("incidents/create.html", categories=categories, subcategories=subcategories, teams=teams, users=users), 500
    flash(f"Incident {ticket.ticket_number} created.", "success")
    return redirect(url_for("incidents.detail", ticket_id=ticket.id))

@incident_bp.get("/<uuid:ticket_id>")
@login_required
def detail(ticket_id):
    ticket = db.session.execute(select(Ticket).where(
        Ticket.id == ticket_id, Ticket.ticket_type == "INCIDENT", _visible_filter(g.current_user)
    )).scalar_one_or_none()
    if not ticket:
        abort(404)
    category = db.session.get(TicketCategory, ticket.category_id)
    subcategory = db.session.get(TicketSubcategory, ticket.subcategory_id) if ticket.subcategory_id else None
    team = db.session.get(Team, ticket.owning_team_id)
    assignee = db.session.get(AppUser, ticket.assignee_id) if ticket.assignee_id else None
    creator = db.session.get(AppUser, ticket.created_by)
    history = db.session.execute(select(TicketStatusHistory).where(
        TicketStatusHistory.ticket_id == ticket.id
    ).order_by(TicketStatusHistory.created_at.desc())).scalars().all()
    comment_page = max(1, request.args.get("comments_page", 1, type=int))
    comments = db.paginate(select(TicketComment).where(
        TicketComment.ticket_id == ticket.id
    ).order_by(TicketComment.created_at.desc(), TicketComment.id.desc()),
        page=comment_page, per_page=20, error_out=False)
    author_ids = {comment.author_id for comment in comments.items}
    authors = {u.id: u for u in db.session.execute(
        select(AppUser).where(AppUser.id.in_(author_ids))
    ).scalars()}
    attachments = db.session.execute(select(TicketAttachment).where(
        TicketAttachment.ticket_id == ticket.id, TicketAttachment.is_deleted.is_(False)
    ).order_by(TicketAttachment.uploaded_at.desc(), TicketAttachment.id.desc())).scalars().all()
    uploader_ids = {item.uploaded_by for item in attachments}
    uploaders = {u.id: u.display_name for u in db.session.execute(
        select(AppUser).where(AppUser.id.in_(uploader_ids))).scalars()}
    return render_template("incidents/detail.html", attachments=attachments, uploaders=uploaders, ticket=ticket, category=category, subcategory=subcategory,
                           team=team, assignee=assignee, creator=creator, history=history,
                           comments=comments, authors=authors,
                           sla_data=__import__('app.sla_engine', fromlist=['snapshot']).snapshot(ticket),
                           workflow_actions=_workflow_actions(ticket, g.current_user),
                           active_users=db.session.execute(select(AppUser).where(AppUser.is_active.is_(True), AppUser.role.in_(["ADMIN", "AGENT"])).order_by(AppUser.display_name)).scalars().all(),
                           active_teams=db.session.execute(select(Team).where(Team.is_active.is_(True)).order_by(Team.name)).scalars().all())

@incident_bp.route("/categories", methods=["GET", "POST"])
@login_required
def categories_admin():
    if g.current_user.role != "ADMIN":
        abort(403)
    if request.method == "POST":
        csrf_check()
        name = request.form.get("name", "").strip()
        if not 1 <= len(name) <= 150:
            abort(400, "Category name must be between 1 and 150 characters.")
        try:
            db.session.add(TicketCategory(ticket_type="INCIDENT", name=name, is_active=True))
            db.session.commit()
            flash("Incident category added.", "success")
        except IntegrityError:
            db.session.rollback()
            flash("That incident category already exists.", "danger")
        return redirect(url_for("incidents.categories_admin"))
    records = db.session.execute(select(TicketCategory).where(
        TicketCategory.ticket_type == "INCIDENT"
    ).order_by(TicketCategory.name)).scalars().all()
    return render_template("incidents/categories.html", records=records)

@incident_bp.post("/categories/<uuid:category_id>/subcategories")
@login_required
def create_subcategory(category_id):
    if g.current_user.role != "ADMIN":
        abort(403)
    csrf_check()
    category = db.session.get(TicketCategory, category_id)
    if not category or category.ticket_type != "INCIDENT" or not category.is_active:
        abort(404)
    name = request.form.get("name", "").strip()
    if not 1 <= len(name) <= 150:
        abort(400)
    try:
        db.session.add(TicketSubcategory(category_id=category_id, name=name, is_active=True))
        db.session.commit()
        flash("Subcategory added.", "success")
    except IntegrityError:
        db.session.rollback()
        flash("That subcategory already exists.", "danger")
    return redirect(url_for("incidents.categories_admin"))


@incident_bp.post("/<uuid:ticket_id>/comments")
@login_required
def add_comment(ticket_id):
    csrf_check()
    user = g.current_user
    if user.role == "VIEWER":
        abort(403)
    ticket = db.session.execute(select(Ticket).where(
        Ticket.id == ticket_id, Ticket.ticket_type == "INCIDENT", _visible_filter(user)
    )).scalar_one_or_none()
    if ticket is None:
        abort(404)
    if ticket.status in ("CLOSED", "CANCELLED"):
        abort(403, "Comments are disabled on closed or cancelled incidents.")
    body = request.form.get("comment_text", "").strip()
    if not body or len(body) > 10000:
        flash("Enter a comment between 1 and 10,000 characters.", "danger")
        return redirect(url_for("incidents.detail", ticket_id=ticket_id) + "#comments")
    try:
        comment = TicketComment(ticket_id=ticket.id, author_id=user.id, comment_text=body)
        db.session.add(comment)
        db.session.flush()
        db.session.add(TicketAuditLog(ticket_id=ticket.id, actor_id=user.id,
                                      action="COMMENT_ADDED", new_values={"comment_id": str(comment.id)}))
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        flash("Comment could not be saved. Please try again.", "danger")
        return redirect(url_for("incidents.detail", ticket_id=ticket_id) + "#comments")
    flash("Comment added successfully.", "success")
    return redirect(url_for("incidents.detail", ticket_id=ticket_id, comments_page=1) + "#comments")


# Workflow decisions are enforced on the server, never based solely on visible buttons.
TERMINAL = {"CLOSED", "CANCELLED"}
WORKFLOW = {
    "NEW": {"start": "IN_PROGRESS", "assign": "ASSIGNED", "cancel": "CANCELLED"},
    "ASSIGNED": {"start": "IN_PROGRESS", "pending": "PENDING_INFORMATION", "hold": "ON_HOLD", "cancel": "CANCELLED"},
    "IN_PROGRESS": {"pending": "PENDING_INFORMATION", "hold": "ON_HOLD", "resolve": "RESOLVED", "cancel": "CANCELLED"},
    "PENDING_INFORMATION": {"resume": "IN_PROGRESS", "hold": "ON_HOLD", "cancel": "CANCELLED"},
    "ON_HOLD": {"resume": "IN_PROGRESS", "pending": "PENDING_INFORMATION", "cancel": "CANCELLED"},
    "RESOLVED": {"submit_review": "REVIEW", "reopen": "IN_PROGRESS", "cancel": "CANCELLED"},
    "REVIEW": {"approve_review": "CLOSED", "reject_review": "IN_PROGRESS", "reopen": "IN_PROGRESS", "cancel": "CANCELLED"},
    "CLOSED": {"reopen": "IN_PROGRESS"},
    "CANCELLED": {},
}
ASSIGNEE_ONLY = {"start", "pending", "hold", "resume", "resolve", "submit_review", "approve_review", "reject_review"}
REASON_REQUIRED = {"pending", "hold", "reject_review", "reopen", "cancel"}


def _workflow_actions(ticket, user):
    if user.role == "VIEWER":
        return []
    allowed = []
    for action in WORKFLOW.get(ticket.status, {}):
        if action == "cancel" and user.role != "ADMIN":
            continue
        if action in ASSIGNEE_ONLY and ticket.assignee_id != user.id:
            continue
        if action == "reopen" and not (user.role == "ADMIN" or ticket.assignee_id == user.id):
            continue
        if action == "start" and ticket.assignee_id is None:
            continue
        if action == "assign":
            continue  # Handled by the assignment form.
        allowed.append(action)
    return allowed


def _get_locked_incident(ticket_id, user):
    # Lock serializes competing changes, and the submitted version prevents stale form updates.
    ticket = db.session.execute(select(Ticket).where(
        Ticket.id == ticket_id, Ticket.ticket_type == "INCIDENT", _visible_filter(user)
    ).with_for_update()).scalar_one_or_none()
    if ticket is None:
        abort(404)
    if request.form.get("version", "") != str(ticket.version):
        db.session.rollback()
        abort(409, "This incident changed since you opened it. Refresh and try again.")
    return ticket


def _audit(ticket, user, action, old, new):
    db.session.add(TicketAuditLog(ticket_id=ticket.id, actor_id=user.id,
                                  action=action, old_values=old, new_values=new))


@incident_bp.post("/<uuid:ticket_id>/assign")
@login_required
def assign(ticket_id):
    csrf_check()
    user = g.current_user
    if user.role == "VIEWER":
        abort(403)
    try:
        ticket = _get_locked_incident(ticket_id, user)
        if ticket.status in TERMINAL or ticket.status == "REVIEW":
            abort(409, "Assignment is unavailable in this status.")
        new_team_id = _uuid(request.form.get("owning_team_id"))
        new_assignee_id = _uuid(request.form.get("assignee_id"))
        team = db.session.get(Team, new_team_id)
        assignee = db.session.get(AppUser, new_assignee_id)
        if not team or not team.is_active or not assignee or not assignee.is_active or assignee.role == "VIEWER":
            abort(400, "Choose an active team and an active Admin/Agent assignee.")
        if user.role != "ADMIN" and new_team_id != ticket.owning_team_id:
            abort(403, "Only Admins may transfer an incident between teams.")
        if new_team_id == ticket.owning_team_id and new_assignee_id == ticket.assignee_id:
            flash("No assignment changes to save.", "info")
            return redirect(url_for("incidents.detail", ticket_id=ticket.id))
        old = {"team": str(ticket.owning_team_id), "assignee": str(ticket.assignee_id) if ticket.assignee_id else None}
        if new_team_id != ticket.owning_team_id:
            db.session.add(TicketTeamHistory(ticket_id=ticket.id, old_team_id=ticket.owning_team_id,
                                              new_team_id=new_team_id, actor_id=user.id))
        if new_assignee_id != ticket.assignee_id:
            db.session.add(TicketAssignmentHistory(ticket_id=ticket.id, old_assignee_id=ticket.assignee_id,
                                                    new_assignee_id=new_assignee_id, actor_id=user.id))
        # Add a readable, permanent activity entry without replacing user comments.
        # It is committed atomically with the assignment and team history records.
        activity_lines = []
        if new_team_id != ticket.owning_team_id:
            previous_team = db.session.get(Team, ticket.owning_team_id)
            activity_lines.append(
                f"Owning team changed from {previous_team.name if previous_team else 'Unknown team'} to {team.name}."
            )
        if new_assignee_id != ticket.assignee_id:
            previous_assignee = db.session.get(AppUser, ticket.assignee_id) if ticket.assignee_id else None
            activity_lines.append(
                f"Assigned user changed from {previous_assignee.display_name if previous_assignee else 'Unassigned'} "
                f"to {assignee.display_name}."
            )
        if activity_lines:
            db.session.add(TicketComment(
                ticket_id=ticket.id, author_id=user.id,
                comment_text="[System activity] " + "\n".join(activity_lines)
            ))
        ticket.owning_team_id = new_team_id
        ticket.assignee_id = new_assignee_id
        if ticket.status == "NEW":
            db.session.add(TicketStatusHistory(ticket_id=ticket.id, from_status="NEW", to_status="ASSIGNED",
                                               actor_id=user.id, reason="Assigned to agent"))
            ticket.status = "ASSIGNED"
        ticket.version += 1
        _audit(ticket, user, "ASSIGNMENT_CHANGED", old, {"team": str(new_team_id), "assignee": str(new_assignee_id)})
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        abort(500, "Unable to update assignment.")
    flash("Assignment updated.", "success")
    return redirect(url_for("incidents.detail", ticket_id=ticket_id))


@incident_bp.post("/<uuid:ticket_id>/workflow")
@login_required
def workflow(ticket_id):
    csrf_check()
    user = g.current_user
    if user.role == "VIEWER":
        abort(403)
    try:
        ticket = _get_locked_incident(ticket_id, user)
        action = request.form.get("action", "")
        if action not in _workflow_actions(ticket, user):
            abort(403, "This workflow action is not permitted.")
        reason = request.form.get("reason", "").strip()
        summary = request.form.get("resolution_summary", "").strip()
        if action in REASON_REQUIRED and not (1 <= len(reason) <= 5000):
            abort(400, "A reason between 1 and 5,000 characters is required.")
        if action == "resolve" and not (1 <= len(summary) <= 10000):
            abort(400, "A resolution summary is required.")
        target = WORKFLOW[ticket.status][action]
        previous = ticket.status
        if action == "resolve":
            ticket.resolution_summary = summary
            ticket.resolved_at = utcnow()
        elif action in ("reopen", "reject_review"):
            ticket.resolved_at = None
            ticket.closed_at = None
            # A rejected resolution must be replaced before the next resolution attempt.
            ticket.resolution_summary = None
        elif action == "approve_review":
            ticket.closed_at = utcnow()
        elif action == "cancel":
            ticket.cancelled_at = utcnow()
        from .sla_engine import transition
        transition(ticket, previous, target, action)
        ticket.status = target
        ticket.version += 1
        db.session.add(TicketStatusHistory(ticket_id=ticket.id, from_status=previous, to_status=target,
                                           actor_id=user.id, reason=reason or (summary if action == "resolve" else action.replace("_", " ").title())))
        _audit(ticket, user, "INCIDENT_" + action.upper(), {"status": previous},
               {"status": target, "reason": reason or None, "resolution_summary": summary if action == "resolve" else None})
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        abort(500, "Unable to update incident status.")
    flash("Incident status updated.", "success")
    return redirect(url_for("incidents.detail", ticket_id=ticket_id))


# Phase 3C — private storage. The service credential stays server-side.
from io import BytesIO
from uuid import uuid4
from flask import current_app, send_file
from werkzeug.utils import secure_filename
from .attachment_storage import StorageError, upload_private, download_private, remove_private

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
ATTACHMENT_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".pdf": "application/pdf", ".txt": "text/plain", ".log": "text/plain",
}


def _attachment_ticket(ticket_id, user, lock=False):
    stmt = select(Ticket).where(Ticket.id == ticket_id, Ticket.ticket_type == "INCIDENT", _visible_filter(user))
    if lock:
        stmt = stmt.with_for_update()
    ticket = db.session.execute(stmt).scalar_one_or_none()
    if ticket is None:
        abort(404)
    return ticket


def _attachment_activity(ticket, user, action, attachment):
    db.session.add(TicketComment(ticket_id=ticket.id, author_id=user.id,
        comment_text=f"[System activity] {action} attachment: {attachment.original_filename}"))
    db.session.add(TicketAuditLog(ticket_id=ticket.id, actor_id=user.id,
        action="ATTACHMENT_" + ("UPLOADED" if action == "Uploaded" else "REMOVED"),
        new_values={"attachment_id": str(attachment.id), "filename": attachment.original_filename}))


@incident_bp.post("/<uuid:ticket_id>/attachments")
@login_required
def upload_attachment(ticket_id):
    csrf_check()
    user = g.current_user
    if user.role == "VIEWER":
        abort(403)
    incoming = request.files.get("attachment")
    if incoming is None or not incoming.filename:
        flash("Choose a file to upload.", "danger")
        return redirect(url_for("incidents.detail", ticket_id=ticket_id) + "#attachments")
    filename = secure_filename(incoming.filename)[:255]
    extension = ("." + filename.rsplit(".", 1)[-1]).lower() if "." in filename else ""
    if not filename or extension not in ATTACHMENT_TYPES:
        flash("Allowed files: JPG, PNG, PDF, TXT and LOG.", "danger")
        return redirect(url_for("incidents.detail", ticket_id=ticket_id) + "#attachments")
    data = incoming.stream.read(MAX_ATTACHMENT_BYTES + 1)
    if not 0 < len(data) <= MAX_ATTACHMENT_BYTES:
        flash("File must be between 1 byte and 10 MB.", "danger")
        return redirect(url_for("incidents.detail", ticket_id=ticket_id) + "#attachments")
    # Reject obvious mismatched binary signatures; plain text must decode as UTF-8.
    if (extension in (".jpg", ".jpeg") and not data.startswith(b"\xff\xd8\xff")) or (extension == ".png" and not data.startswith(b"\x89PNG\r\n\x1a\n")) or (extension == ".pdf" and not data.startswith(b"%PDF-")):
        flash("File content does not match its extension.", "danger")
        return redirect(url_for("incidents.detail", ticket_id=ticket_id) + "#attachments")
    if extension in (".txt", ".log"):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            flash("Text and log files must be UTF-8 encoded.", "danger")
            return redirect(url_for("incidents.detail", ticket_id=ticket_id) + "#attachments")
    path = None
    try:
        ticket = _attachment_ticket(ticket_id, user, lock=True)
        if ticket.status in ("CLOSED", "CANCELLED"):
            abort(403, "Attachments cannot be added to closed or cancelled incidents.")
        count = db.session.scalar(select(func.count(TicketAttachment.id)).where(
            TicketAttachment.ticket_id == ticket.id, TicketAttachment.is_deleted.is_(False)))
        if count >= 5:
            flash("Maximum of five active attachments reached.", "warning")
            return redirect(url_for("incidents.detail", ticket_id=ticket_id) + "#attachments")
        path = f"incidents/{ticket.id}/{uuid4().hex}/{filename}"
        upload_private(path, data, ATTACHMENT_TYPES[extension])
        attachment = TicketAttachment(ticket_id=ticket.id, storage_path=path,
            original_filename=filename, content_type=ATTACHMENT_TYPES[extension],
            size_bytes=len(data), uploaded_by=user.id)
        db.session.add(attachment)
        db.session.flush()
        _attachment_activity(ticket, user, "Uploaded", attachment)
        db.session.commit()
    except StorageError:
        db.session.rollback()
        flash("Storage upload failed. Check the private bucket configuration.", "danger")
        return redirect(url_for("incidents.detail", ticket_id=ticket_id) + "#attachments")
    except SQLAlchemyError:
        db.session.rollback()
        if path:
            try:
                remove_private(path)
            except StorageError:
                current_app.logger.warning("Orphaned storage object needs cleanup")
        flash("Unable to save attachment metadata.", "danger")
        return redirect(url_for("incidents.detail", ticket_id=ticket_id) + "#attachments")
    flash("Attachment uploaded.", "success")
    return redirect(url_for("incidents.detail", ticket_id=ticket_id) + "#attachments")


@incident_bp.get("/<uuid:ticket_id>/attachments/<uuid:attachment_id>/download")
@login_required
def download_attachment(ticket_id, attachment_id):
    ticket = _attachment_ticket(ticket_id, g.current_user)
    attachment = db.session.execute(select(TicketAttachment).where(
        TicketAttachment.id == attachment_id, TicketAttachment.ticket_id == ticket.id,
        TicketAttachment.is_deleted.is_(False))).scalar_one_or_none()
    if attachment is None:
        abort(404)
    try:
        payload = download_private(attachment.storage_path)
    except StorageError:
        abort(502, "Unable to retrieve attachment from private storage.")
    return send_file(BytesIO(payload), mimetype="application/octet-stream", as_attachment=True,
                     download_name=attachment.original_filename, max_age=0)


@incident_bp.post("/<uuid:ticket_id>/attachments/<uuid:attachment_id>/remove")
@login_required
def remove_attachment(ticket_id, attachment_id):
    csrf_check()
    user = g.current_user
    if user.role == "VIEWER":
        abort(403)
    try:
        ticket = _attachment_ticket(ticket_id, user, lock=True)
        if ticket.status in ("CLOSED", "CANCELLED"):
            abort(403, "Attachments cannot be removed from closed or cancelled incidents.")
        attachment = db.session.execute(select(TicketAttachment).where(
            TicketAttachment.id == attachment_id, TicketAttachment.ticket_id == ticket.id,
            TicketAttachment.is_deleted.is_(False))).scalar_one_or_none()
        if attachment is None:
            abort(404)
        if user.role != "ADMIN" and attachment.uploaded_by != user.id:
            abort(403, "Only the uploader or an administrator can remove this attachment.")
        attachment.is_deleted = True
        attachment.deleted_by = user.id
        attachment.deleted_at = utcnow()
        _attachment_activity(ticket, user, "Removed", attachment)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        flash("Unable to remove attachment.", "danger")
        return redirect(url_for("incidents.detail", ticket_id=ticket_id) + "#attachments")
    flash("Attachment removed from the active list; audit history retained.", "success")
    return redirect(url_for("incidents.detail", ticket_id=ticket_id) + "#attachments")
