"""Permission-scoped ticket reports and CSV/XLSX exports (Phase 6B)."""
import csv
import io
from datetime import datetime, date, time, timedelta, timezone
from uuid import UUID
from flask import Blueprint, Response, abort, g, render_template, request, send_file
from sqlalchemy import select, or_, func
from .auth import login_required
from .extensions import db
from .models.identity import AppUser, Team, UserTeam
from .models.ticket import Ticket

reports_bp = Blueprint('reports', __name__, url_prefix='/reports')
EXPORT_LIMIT = 10000
COLUMNS = ('Ticket Number', 'Type', 'Title', 'Status', 'Priority', 'Team', 'Assignee', 'Created By', 'Created At (UTC)', 'Updated At (UTC)', 'Environment', 'Resolution Summary', 'Completion Summary')

def _visibility():
    user = g.current_user
    if user.role == 'ADMIN':
        return True
    memberships = select(UserTeam.team_id).where(UserTeam.user_id == user.id)
    return or_(Ticket.created_by == user.id, Ticket.assignee_id == user.id,
               Ticket.owning_team_id.in_(memberships))

def _uuid(raw):
    if not raw:
        return None
    try:
        return UUID(raw)
    except (TypeError, ValueError, AttributeError):
        abort(400, 'Invalid filter identifier.')

def _date(raw):
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        abort(400, 'Dates must be in YYYY-MM-DD format.')

def _filters():
    params = {key: request.args.get(key, '').strip() for key in
              ('q', 'ticket_type', 'status', 'priority', 'team_id', 'assignee_id', 'date_from', 'date_to')}
    if len(params['q']) > 100:
        abort(400, 'Search is limited to 100 characters.')
    if params['ticket_type'] not in ('', 'INCIDENT', 'SERVICE_REQUEST'):
        abort(400, 'Invalid ticket type.')
    statuses = {'NEW', 'ASSIGNED', 'IN_PROGRESS', 'PENDING_INFORMATION', 'ON_HOLD', 'RESOLVED', 'REVIEW', 'CLOSED', 'CANCELLED', 'COMPLETED'}
    priorities = {'P1', 'P2', 'P3', 'P4', 'HIGH', 'MEDIUM', 'LOW'}
    if params['status'] and params['status'] not in statuses:
        abort(400, 'Invalid status.')
    if params['priority'] and params['priority'] not in priorities:
        abort(400, 'Invalid priority.')
    start, end = _date(params['date_from']), _date(params['date_to'])
    if start and end and start > end:
        abort(400, 'Start date cannot be later than end date.')
    query = select(Ticket).where(_visibility(), Ticket.ticket_type.in_(('INCIDENT','SERVICE_REQUEST')))
    if params['ticket_type']:
        query = query.where(Ticket.ticket_type == params['ticket_type'])
    if params['status']:
        query = query.where(Ticket.status == params['status'])
    if params['priority']:
        query = query.where(Ticket.priority_code == params['priority'])
    if params['team_id']:
        query = query.where(Ticket.owning_team_id == _uuid(params['team_id']))
    if params['assignee_id']:
        query = query.where(Ticket.assignee_id == _uuid(params['assignee_id']))
    if start:
        query = query.where(Ticket.created_at >= datetime.combine(start, time.min, timezone.utc))
    if end:
        query = query.where(Ticket.created_at < datetime.combine(end + timedelta(days=1), time.min, timezone.utc))
    if params['q']:
        pattern = '%' + params['q'].replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        query = query.where(or_(Ticket.ticket_number.ilike(pattern, escape='\\'), Ticket.title.ilike(pattern, escape='\\')))
    return query, params

def _names(records):
    team_ids = {r.owning_team_id for r in records}
    user_ids = {uid for r in records for uid in (r.assignee_id, r.created_by) if uid}
    teams = {t.id: t.name for t in db.session.execute(select(Team).where(Team.id.in_(team_ids))).scalars()}
    users = {u.id: u.display_name for u in db.session.execute(select(AppUser).where(AppUser.id.in_(user_ids))).scalars()}
    return teams, users

def _safe_cell(value):
    """Prevent spreadsheet formula execution in exported user-entered fields."""
    text = '' if value is None else str(value)
    if text.lstrip().startswith(('=', '+', '-', '@')) or text.startswith(('\t', '\r', '\n')):
        return "'" + text
    return text

def _row(ticket, teams, users):
    return [ticket.ticket_number, 'Incident' if ticket.ticket_type == 'INCIDENT' else 'Service Request',
            ticket.title, ticket.status.replace('_', ' ').title(), ticket.priority_code,
            teams.get(ticket.owning_team_id, ''), users.get(ticket.assignee_id, 'Unassigned'),
            users.get(ticket.created_by, ''), ticket.created_at.strftime('%Y-%m-%d %H:%M:%S') if ticket.created_at else '',
            ticket.updated_at.strftime('%Y-%m-%d %H:%M:%S') if ticket.updated_at else '',
            ticket.environment or '', ticket.resolution_summary or '', ticket.completion_summary or '']

@reports_bp.get('/')
@login_required
def index():
    query, filters = _filters()
    page = max(1, min(request.args.get('page', 1, type=int), 100000))
    records = db.paginate(query.order_by(Ticket.created_at.desc(), Ticket.id.desc()), page=page, per_page=25, error_out=False)
    teams, users = _names(records.items)
    all_teams = db.session.execute(select(Team).order_by(Team.name)).scalars().all()
    all_users = db.session.execute(select(AppUser).order_by(AppUser.display_name)).scalars().all()
    return render_template('reports.html', records=records, filters=filters, teams=teams, users=users,
                           all_teams=all_teams, all_users=all_users)

@reports_bp.get('/export/<format>')
@login_required
def export(format):
    if format not in ('csv', 'xlsx'):
        abort(404)
    query, _ = _filters()
    query = query.order_by(Ticket.created_at.desc(), Ticket.id.desc()).limit(EXPORT_LIMIT + 1)
    records = db.session.execute(query).scalars().all()
    if len(records) > EXPORT_LIMIT:
        abort(413, f'Export is limited to {EXPORT_LIMIT:,} tickets. Narrow your filters.')
    teams, users = _names(records)
    filename = 'uom-ticket-report-' + datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    if format == 'csv':
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(COLUMNS)
        for ticket in records:
            writer.writerow([_safe_cell(v) for v in _row(ticket, teams, users)])
        return Response('\ufeff' + output.getvalue(), mimetype='text/csv; charset=utf-8',
                        headers={'Content-Disposition': f'attachment; filename="{filename}.csv"', 'Cache-Control': 'no-store'})
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = 'Tickets'
    ws.append(COLUMNS)
    for cell in ws[1]:
        cell.fill = PatternFill('solid', fgColor='344B3A')
        cell.font = Font(color='FFFFFF', bold=True)
    for ticket in records:
        ws.append([_safe_cell(v) for v in _row(ticket, teams, users)])
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions
    for index, width in enumerate((19, 19, 46, 22, 12, 24, 26, 26, 23, 23, 18, 46, 46), 1):
        ws.column_dimensions[get_column_letter(index)].width = width
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    response = send_file(output, as_attachment=True, download_name=f'{filename}.xlsx',
                         mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response.headers['Cache-Control'] = 'no-store'
    return response
