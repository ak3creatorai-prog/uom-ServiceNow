"""Phase 4 — Service Request management (no SLA)."""
from uuid import UUID
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy import select, or_, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from .auth import login_required, csrf_check
from .extensions import db
from .ticket_numbers import format_ticket_number
from .models.base import utcnow
from .models.identity import AppUser, Team, UserTeam
from .models.catalog import TicketCategory, TicketSubcategory, TicketNumberCounter
from .models.ticket import Ticket
from .models.history import TicketAuditLog, TicketStatusHistory, TicketAssignmentHistory, TicketTeamHistory, TicketComment

sr_bp = Blueprint("service_requests", __name__, url_prefix="/service-requests")
TERMINAL = {"COMPLETED", "CANCELLED"}
FLOW = {"NEW": {}, "ASSIGNED": {"start": "IN_PROGRESS", "hold": "ON_HOLD"},
        "IN_PROGRESS": {"hold": "ON_HOLD", "complete": "COMPLETED"},
        "ON_HOLD": {"resume": "IN_PROGRESS"}, "COMPLETED": {}, "CANCELLED": {}}

def parse_id(raw):
    try: return UUID(str(raw))
    except (ValueError, TypeError, AttributeError): abort(400, "Invalid identifier")

def visibility(user):
    if user.role == "ADMIN": return True
    return or_(Ticket.created_by == user.id, Ticket.assignee_id == user.id,
               Ticket.owning_team_id.in_(select(UserTeam.team_id).where(UserTeam.user_id == user.id)))

def lookup():
    categories = db.session.execute(select(TicketCategory).where(TicketCategory.ticket_type == "SERVICE_REQUEST", TicketCategory.is_active.is_(True)).order_by(TicketCategory.name)).scalars().all()
    subs = db.session.execute(select(TicketSubcategory).where(TicketSubcategory.category_id.in_([c.id for c in categories]), TicketSubcategory.is_active.is_(True)).order_by(TicketSubcategory.name)).scalars().all() if categories else []
    teams = db.session.execute(select(Team).where(Team.is_active.is_(True)).order_by(Team.name)).scalars().all()
    users = db.session.execute(select(AppUser).where(AppUser.is_active.is_(True), AppUser.role.in_(["ADMIN","AGENT"])).order_by(AppUser.display_name)).scalars().all()
    return categories, subs, teams, users

def locked(ticket_id):
    ticket = db.session.execute(select(Ticket).where(Ticket.id == ticket_id, Ticket.ticket_type == "SERVICE_REQUEST", visibility(g.current_user)).with_for_update()).scalar_one_or_none()
    if not ticket: abort(404)
    if request.form.get("version") != str(ticket.version):
        db.session.rollback(); abort(409, "Request changed. Refresh and try again.")
    return ticket

def audit(ticket, action, old=None, new=None):
    db.session.add(TicketAuditLog(ticket_id=ticket.id, actor_id=g.current_user.id, action=action, old_values=old, new_values=new))

def activity(ticket, message):
    db.session.add(TicketComment(ticket_id=ticket.id, author_id=g.current_user.id, comment_text="[System activity] " + message))

@sr_bp.get("/")
@login_required
def index():
    q = select(Ticket).where(Ticket.ticket_type == "SERVICE_REQUEST", visibility(g.current_user))
    term = request.args.get("q", "").strip()[:100]
    if term: q = q.where(or_(Ticket.ticket_number.ilike(f"%{term}%"), Ticket.title.ilike(f"%{term}%")))
    status = request.args.get("status", "")
    priority = request.args.get("priority", "")
    if status in ("NEW", "ASSIGNED", "IN_PROGRESS", "ON_HOLD", "COMPLETED", "CANCELLED"): q = q.where(Ticket.status == status)
    if priority in ("HIGH", "MEDIUM", "LOW"): q = q.where(Ticket.priority_code == priority)
    page = max(1, request.args.get("page", 1, type=int))
    records = db.paginate(q.order_by(Ticket.created_at.desc()), page=page, per_page=20, error_out=False)
    teams = {t.id:t.name for t in db.session.execute(select(Team).where(Team.id.in_([t.owning_team_id for t in records.items]))).scalars()}
    users = {u.id:u.display_name for u in db.session.execute(select(AppUser).where(AppUser.id.in_([t.assignee_id for t in records.items if t.assignee_id]))).scalars()}
    return render_template("service_requests/list.html", records=records, teams=teams, users=users, term=term, status=status, priority=priority)

@sr_bp.route("/new", methods=["GET", "POST"])
@login_required
def create():
    if g.current_user.role == "VIEWER": abort(403)
    categories, subs, teams, users = lookup()
    if request.method == "GET": return render_template("service_requests/create.html", categories=categories, subcategories=subs, teams=teams, users=users)
    csrf_check()
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    priority = request.form.get("priority", "MEDIUM")
    environment = request.form.get("environment", "").strip()
    if not 1 <= len(title) <= 250 or not 1 <= len(description) <= 20000 or priority not in ("HIGH", "MEDIUM", "LOW") or len(environment) > 100:
        abort(400, "Invalid request details")
    category_id = parse_id(request.form.get("category_id")); team_id = parse_id(request.form.get("owning_team_id"))
    sub_id = parse_id(request.form["subcategory_id"]) if request.form.get("subcategory_id") else None
    assignee_id = parse_id(request.form["assignee_id"]) if request.form.get("assignee_id") else None
    category = db.session.get(TicketCategory, category_id); team = db.session.get(Team, team_id)
    if not category or category.ticket_type != "SERVICE_REQUEST" or not category.is_active or not team or not team.is_active: abort(400)
    if sub_id:
        sub = db.session.get(TicketSubcategory, sub_id)
        if not sub or not sub.is_active or sub.category_id != category_id: abort(400)
    if assignee_id:
        assignee = db.session.get(AppUser, assignee_id)
        if not assignee or not assignee.is_active or assignee.role not in ("ADMIN", "AGENT"): abort(400)
    if g.current_user.role != "ADMIN" and not db.session.execute(select(UserTeam).where(UserTeam.user_id == g.current_user.id, UserTeam.team_id == team_id)).scalar_one_or_none(): abort(403)
    try:
        db.session.execute(text("INSERT INTO ims.ticket_number_counters(ticket_type,last_number) VALUES ('SERVICE_REQUEST',1) ON CONFLICT(ticket_type) DO UPDATE SET last_number=ims.ticket_number_counters.last_number+1"))
        number = db.session.execute(select(TicketNumberCounter.last_number).where(TicketNumberCounter.ticket_type == "SERVICE_REQUEST")).scalar_one()
        ticket = Ticket(ticket_number=format_ticket_number("SERVICE_REQUEST", number), ticket_type="SERVICE_REQUEST", title=title, description=description,
                        status="ASSIGNED" if assignee_id else "NEW", priority_code=priority, category_id=category_id,
                        subcategory_id=sub_id, environment=environment or None, owning_team_id=team_id, assignee_id=assignee_id, created_by=g.current_user.id)
        db.session.add(ticket); db.session.flush()
        db.session.add(TicketStatusHistory(ticket_id=ticket.id, from_status=None, to_status=ticket.status, actor_id=g.current_user.id, reason="Request created"))
        db.session.add(TicketTeamHistory(ticket_id=ticket.id, old_team_id=None, new_team_id=team_id, actor_id=g.current_user.id))
        if assignee_id: db.session.add(TicketAssignmentHistory(ticket_id=ticket.id, old_assignee_id=None, new_assignee_id=assignee_id, actor_id=g.current_user.id))
        audit(ticket, "SERVICE_REQUEST_CREATED", new={"number":ticket.ticket_number, "status":ticket.status})
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback(); abort(500, "Could not create request")
    flash(f"Service request {ticket.ticket_number} created", "success")
    return redirect(url_for("service_requests.detail", ticket_id=ticket.id))

@sr_bp.get("/<uuid:ticket_id>")
@login_required
def detail(ticket_id):
    ticket = db.session.execute(select(Ticket).where(Ticket.id == ticket_id, Ticket.ticket_type == "SERVICE_REQUEST", visibility(g.current_user))).scalar_one_or_none()
    if not ticket: abort(404)
    categories, subs, active_teams, active_users = lookup()
    comments_page = max(1, request.args.get("comments_page", 1, type=int))
    comments = db.paginate(select(TicketComment).where(TicketComment.ticket_id == ticket.id).order_by(TicketComment.created_at.desc(), TicketComment.id.desc()), page=comments_page, per_page=20, error_out=False)
    authors = {u.id:u for u in db.session.execute(select(AppUser).where(AppUser.id.in_([c.author_id for c in comments.items]))).scalars()}
    history = db.session.execute(select(TicketStatusHistory).where(TicketStatusHistory.ticket_id == ticket.id).order_by(TicketStatusHistory.created_at.desc())).scalars().all()
    actions = []
    if g.current_user.role != "VIEWER":
        if g.current_user.role == "ADMIN" and ticket.status not in TERMINAL: actions.append("cancel")
        if ticket.assignee_id == g.current_user.id: actions += list(FLOW[ticket.status])
    return render_template("service_requests/detail.html", ticket=ticket, category=db.session.get(TicketCategory,ticket.category_id),
        subcategory=db.session.get(TicketSubcategory,ticket.subcategory_id) if ticket.subcategory_id else None,
        team=db.session.get(Team,ticket.owning_team_id), assignee=db.session.get(AppUser,ticket.assignee_id) if ticket.assignee_id else None,
        creator=db.session.get(AppUser,ticket.created_by), comments=comments, authors=authors, history=history,
        active_teams=active_teams, active_users=active_users, workflow_actions=actions)

@sr_bp.post("/<uuid:ticket_id>/comments")
@login_required
def add_comment(ticket_id):
    csrf_check()
    if g.current_user.role == "VIEWER": abort(403)
    ticket = db.session.execute(select(Ticket).where(Ticket.id == ticket_id, Ticket.ticket_type == "SERVICE_REQUEST", visibility(g.current_user))).scalar_one_or_none()
    if not ticket: abort(404)
    if ticket.status in TERMINAL: abort(403)
    body = request.form.get("comment_text", "").strip()
    if not 1 <= len(body) <= 10000: abort(400)
    try:
        comment = TicketComment(ticket_id=ticket.id, author_id=g.current_user.id, comment_text=body)
        db.session.add(comment); db.session.flush()
        audit(ticket, "COMMENT_ADDED", new={"comment_id":str(comment.id)})
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback(); abort(500)
    return redirect(url_for("service_requests.detail", ticket_id=ticket.id) + "#comments")

@sr_bp.post("/<uuid:ticket_id>/assign")
@login_required
def assign(ticket_id):
    csrf_check()
    if g.current_user.role == "VIEWER": abort(403)
    try:
        ticket = locked(ticket_id)
        if ticket.status in TERMINAL: abort(409)
        team_id = parse_id(request.form.get("owning_team_id")); user_id = parse_id(request.form.get("assignee_id"))
        team = db.session.get(Team, team_id); user = db.session.get(AppUser, user_id)
        if not team or not team.is_active or not user or not user.is_active or user.role not in ("ADMIN", "AGENT"): abort(400)
        if g.current_user.role != "ADMIN" and team_id != ticket.owning_team_id: abort(403)
        if team_id == ticket.owning_team_id and user_id == ticket.assignee_id:
            db.session.rollback(); return redirect(url_for("service_requests.detail", ticket_id=ticket.id))
        messages = []
        old = {"team":str(ticket.owning_team_id),"assignee":str(ticket.assignee_id) if ticket.assignee_id else None}
        if team_id != ticket.owning_team_id:
            previous = db.session.get(Team,ticket.owning_team_id)
            messages.append(f"Owning team changed from {previous.name if previous else 'Unknown'} to {team.name}.")
            db.session.add(TicketTeamHistory(ticket_id=ticket.id, old_team_id=ticket.owning_team_id, new_team_id=team_id, actor_id=g.current_user.id))
        if user_id != ticket.assignee_id:
            previous = db.session.get(AppUser,ticket.assignee_id) if ticket.assignee_id else None
            messages.append(f"Assigned user changed from {previous.display_name if previous else 'Unassigned'} to {user.display_name}.")
            db.session.add(TicketAssignmentHistory(ticket_id=ticket.id, old_assignee_id=ticket.assignee_id, new_assignee_id=user_id, actor_id=g.current_user.id))
        ticket.owning_team_id = team_id; ticket.assignee_id = user_id
        if ticket.status == "NEW":
            ticket.status = "ASSIGNED"
            db.session.add(TicketStatusHistory(ticket_id=ticket.id, from_status="NEW", to_status="ASSIGNED", actor_id=g.current_user.id, reason="Assigned"))
        activity(ticket,"\n".join(messages)); ticket.version += 1
        audit(ticket,"ASSIGNMENT_CHANGED",old,{"team":str(team_id),"assignee":str(user_id)})
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback(); abort(500)
    flash("Assignment updated", "success")
    return redirect(url_for("service_requests.detail",ticket_id=ticket_id))

@sr_bp.post("/<uuid:ticket_id>/workflow")
@login_required
def workflow(ticket_id):
    csrf_check()
    if g.current_user.role == "VIEWER": abort(403)
    try:
        ticket = locked(ticket_id)
        action = request.form.get("action", "")
        if ticket.status in TERMINAL: abort(409)
        if action == "cancel":
            if g.current_user.role != "ADMIN": abort(403)
            target = "CANCELLED"
        else:
            if ticket.assignee_id != g.current_user.id or action not in FLOW[ticket.status]: abort(403)
            target = FLOW[ticket.status][action]
        reason = request.form.get("reason", "").strip()
        summary = request.form.get("completion_summary", "").strip()
        if action in ("hold", "cancel") and not 1 <= len(reason) <= 5000: abort(400, "Reason required")
        if action == "complete" and not 1 <= len(summary) <= 10000: abort(400, "Completion summary required")
        previous = ticket.status
        if action == "complete": ticket.completion_summary = summary; ticket.completed_at = utcnow()
        if action == "cancel": ticket.cancelled_at = utcnow()
        ticket.status = target; ticket.version += 1
        db.session.add(TicketStatusHistory(ticket_id=ticket.id, from_status=previous, to_status=target, actor_id=g.current_user.id, reason=reason or summary or action.replace('_',' ').title()))
        activity(ticket, f"Status changed from {previous.replace('_',' ').title()} to {target.replace('_',' ').title()}." + (f" Reason: {reason}" if reason else ""))
        audit(ticket,"SERVICE_REQUEST_"+action.upper(),{"status":previous},{"status":target,"reason":reason or None})
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback(); abort(500)
    flash("Request updated", "success")
    return redirect(url_for("service_requests.detail",ticket_id=ticket_id))

@sr_bp.route("/categories",methods=["GET","POST"])
@login_required
def categories_admin():
    if g.current_user.role != "ADMIN": abort(403)
    if request.method == "POST":
        csrf_check(); name = request.form.get("name", "").strip()
        if not 1 <= len(name) <= 150: abort(400)
        try:
            db.session.add(TicketCategory(ticket_type="SERVICE_REQUEST",name=name,is_active=True)); db.session.commit()
        except IntegrityError:
            db.session.rollback(); flash("Category already exists", "danger")
        return redirect(url_for("service_requests.categories_admin"))
    records = db.session.execute(select(TicketCategory).where(TicketCategory.ticket_type == "SERVICE_REQUEST").order_by(TicketCategory.name)).scalars().all()
    return render_template("service_requests/categories.html",records=records)

@sr_bp.post("/categories/<uuid:category_id>/subcategories")
@login_required
def create_subcategory(category_id):
    if g.current_user.role != "ADMIN": abort(403)
    csrf_check(); category = db.session.get(TicketCategory,category_id)
    if not category or category.ticket_type != "SERVICE_REQUEST" or not category.is_active: abort(404)
    name = request.form.get("name", "").strip()
    if not 1 <= len(name) <= 150: abort(400)
    try:
        db.session.add(TicketSubcategory(category_id=category_id,name=name,is_active=True)); db.session.commit()
    except IntegrityError:
        db.session.rollback(); flash("Subcategory already exists", "danger")
    return redirect(url_for("service_requests.categories_admin"))
