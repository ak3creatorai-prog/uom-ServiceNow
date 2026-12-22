"""Phase 6A permission-scoped dashboard (read-only)."""
from flask import Blueprint, g, render_template, request
from sqlalchemy import select, func, or_, and_
from .auth import login_required, roles_required
from .extensions import db
from .models.identity import AppUser, Team, UserTeam
from .models.ticket import Ticket
from .models.sla import IncidentSlaCycle
from .sla_engine import snapshot

main_bp = Blueprint('main', __name__)
INCIDENT_OPEN = ('NEW', 'ASSIGNED', 'IN_PROGRESS', 'PENDING_INFORMATION', 'ON_HOLD', 'RESOLVED', 'REVIEW')
REQUEST_OPEN = ('NEW', 'ASSIGNED', 'IN_PROGRESS', 'ON_HOLD')

def _visibility(user):
    if user.role == 'ADMIN':
        return True
    team_ids = select(UserTeam.team_id).where(UserTeam.user_id == user.id)
    return or_(Ticket.ticket_type == 'CHANGE_REQUEST', Ticket.created_by == user.id, Ticket.assignee_id == user.id,
               Ticket.owning_team_id.in_(team_ids))

@main_bp.get('/')
@login_required
def dashboard():
    scope = 'all' if request.args.get('scope') == 'all' else 'my'
    ticket_type = request.args.get('ticket_type', '')
    if ticket_type not in ('INCIDENT', 'SERVICE_REQUEST', 'CHANGE_REQUEST'):
        ticket_type = ''
    visible = _visibility(g.current_user)
    if scope == 'my':
        visible = and_(visible, or_(Ticket.created_by == g.current_user.id, Ticket.assignee_id == g.current_user.id))
    if ticket_type:
        visible = and_(visible, Ticket.ticket_type == ticket_type)
    base = select(Ticket).where(visible)
    def count(*criteria):
        return db.session.scalar(select(func.count(Ticket.id)).where(visible, *criteria)) or 0
    total = count()
    incident_total = count(Ticket.ticket_type == 'INCIDENT')
    request_total = count(Ticket.ticket_type == 'SERVICE_REQUEST')
    change_total = count(Ticket.ticket_type == 'CHANGE_REQUEST')
    open_changes = count(Ticket.ticket_type == 'CHANGE_REQUEST', Ticket.status.not_in(('CLOSED','CANCELLED')))
    open_incidents = count(Ticket.ticket_type == 'INCIDENT', Ticket.status.in_(INCIDENT_OPEN))
    open_requests = count(Ticket.ticket_type == 'SERVICE_REQUEST', Ticket.status.in_(REQUEST_OPEN))
    completed = count(or_(
        (Ticket.ticket_type == 'INCIDENT') & (Ticket.status == 'CLOSED'),
        (Ticket.ticket_type == 'SERVICE_REQUEST') & (Ticket.status == 'COMPLETED'),
        (Ticket.ticket_type == 'CHANGE_REQUEST') & (Ticket.status == 'CLOSED')))
    status_rows = db.session.execute(select(Ticket.ticket_type, Ticket.status, func.count(Ticket.id))
        .where(visible).group_by(Ticket.ticket_type, Ticket.status)).all()
    statuses = [{'type': t, 'status': s, 'count': n} for t, s, n in status_rows]
    priority_rows = db.session.execute(select(Ticket.ticket_type, Ticket.priority_code, func.count(Ticket.id))
        .where(visible).group_by(Ticket.ticket_type, Ticket.priority_code)).all()
    priorities = [{'type': t, 'priority': p, 'count': n} for t, p, n in priority_rows]
    # Only active, visible incidents count towards current SLA health. Use the
    # latest cycle of each type, so reopened incidents are not double counted.
    # snapshot() applies the same UK business-hours and pause rules as detail.
    active_incidents = db.session.execute(select(Ticket).where(
        visible, Ticket.ticket_type == 'INCIDENT', Ticket.status.in_(INCIDENT_OPEN))).scalars().all()
    warning_ids, breached_ids, tracked_ids = set(), set(), set()
    for ticket in active_incidents:
        latest = {}
        for entry in snapshot(ticket):
            if entry['kind'] not in latest or entry['cycle'] > latest[entry['kind']]['cycle']:
                latest[entry['kind']] = entry
        if not latest:
            continue
        tracked_ids.add(ticket.id)
        if any(v['breached'] for v in latest.values()):
            breached_ids.add(ticket.id)
        elif any(v['warning'] for v in latest.values()):
            warning_ids.add(ticket.id)
    sla = {'tracked':len(tracked_ids), 'warning':len(warning_ids),
           'breached':len(breached_ids), 'on_track':len(tracked_ids-warning_ids-breached_ids),
           'untracked':len(active_incidents)-len(tracked_ids)}
    metric_filters = {
        'total': True,
        'open_incidents': and_(Ticket.ticket_type == 'INCIDENT', Ticket.status.in_(INCIDENT_OPEN)),
        'open_requests': and_(Ticket.ticket_type == 'SERVICE_REQUEST', Ticket.status.in_(REQUEST_OPEN)),
        'open_changes': and_(Ticket.ticket_type == 'CHANGE_REQUEST', Ticket.status.not_in(('CLOSED','CANCELLED'))),
        'completed': or_(and_(Ticket.ticket_type == 'INCIDENT', Ticket.status == 'CLOSED'),
                        and_(Ticket.ticket_type == 'SERVICE_REQUEST', Ticket.status == 'COMPLETED'),
                        and_(Ticket.ticket_type == 'CHANGE_REQUEST', Ticket.status == 'CLOSED')),
        'sla_warning': Ticket.id.in_(warning_ids),
        'sla_breached': Ticket.id.in_(breached_ids),
    }
    metric = request.args.get('metric', '')
    if metric not in metric_filters:
        metric = ''
    ticket_page = db.paginate(base.where(metric_filters.get(metric, True))
        .order_by(Ticket.created_at.desc(), Ticket.id.desc()),
        page=max(1, request.args.get('page', 1, type=int)), per_page=25 if metric else 8, error_out=False)
    recent = ticket_page.items
    team_ids = {t.owning_team_id for t in recent}
    assignee_ids = {t.assignee_id for t in recent if t.assignee_id}
    teams_by_id = {t.id:t.name for t in db.session.execute(select(Team).where(Team.id.in_(team_ids))).scalars()}
    users_by_id = {u.id:u.display_name for u in db.session.execute(select(AppUser).where(AppUser.id.in_(assignee_ids))).scalars()}
    admin_counts = None
    if g.current_user.role == 'ADMIN':
        admin_counts = {'users':db.session.scalar(select(func.count(AppUser.id))) or 0,
                        'teams':db.session.scalar(select(func.count(Team.id))) or 0}
    return render_template('dashboard.html', total=total, incident_total=incident_total,
        request_total=request_total, change_total=change_total, open_changes=open_changes, open_incidents=open_incidents, open_requests=open_requests,
        completed=completed, statuses=statuses, priorities=priorities, recent=recent,
        teams_by_id=teams_by_id, users_by_id=users_by_id, sla=sla, admin_counts=admin_counts,
        scope=scope, ticket_type=ticket_type, metric=metric, ticket_page=ticket_page)

@main_bp.get('/admin')
@roles_required('ADMIN')
def admin_home():
    return render_template('admin.html')
