"""Phase 6C: incident-only SLA analytics and compliance reporting."""
import csv
import io
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID
from flask import Blueprint, abort, g, render_template, request, Response, send_file
from sqlalchemy import select, or_, func
from .auth import login_required
from .extensions import db
from .models.ticket import Ticket
from .models.identity import Team, AppUser, UserTeam
from .models.sla import IncidentSlaCycle
from .sla_engine import _elapsed

sla_analytics_bp = Blueprint('sla_analytics', __name__, url_prefix='/sla-analytics')
MAX_TICKETS = 2000


def _uuid(value):
    if not value:
        return None
    try:
        return UUID(value)
    except (ValueError, TypeError, AttributeError):
        abort(400, 'Invalid identifier.')


def _date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        abort(400, 'Invalid date; use YYYY-MM-DD.')


def _scope():
    if g.current_user.role == 'ADMIN':
        return True
    memberships = select(UserTeam.team_id).where(UserTeam.user_id == g.current_user.id)
    return or_(Ticket.created_by == g.current_user.id, Ticket.assignee_id == g.current_user.id,
               Ticket.owning_team_id.in_(memberships))


def _query():
    params = {k: request.args.get(k, '').strip() for k in
              ('date_from', 'date_to', 'team_id', 'assignee_id', 'priority', 'state', 'q')}
    if len(params['q']) > 100 or params['priority'] not in ('', 'P1', 'P2', 'P3', 'P4') or params['state'] not in ('', 'ON_TRACK', 'WARNING', 'BREACHED', 'COMPLETED', 'PAUSED', 'PROVISIONAL', 'NO_DATA'):
        abort(400, 'Invalid report filters.')
    start, end = _date(params['date_from']), _date(params['date_to'])
    if start and end and start > end:
        abort(400, 'Start date must be on or before end date.')
    q = select(Ticket).where(Ticket.ticket_type == 'INCIDENT', _scope())
    if params['priority']:
        q = q.where(Ticket.priority_code == params['priority'])
    if params['team_id']:
        q = q.where(Ticket.owning_team_id == _uuid(params['team_id']))
    if params['assignee_id']:
        q = q.where(Ticket.assignee_id == _uuid(params['assignee_id']))
    if start:
        q = q.where(Ticket.created_at >= datetime.combine(start, time.min, timezone.utc))
    if end:
        q = q.where(Ticket.created_at < datetime.combine(end + timedelta(days=1), time.min, timezone.utc))
    if params['q']:
        pattern = '%' + params['q'].replace('\\','\\\\').replace('%','\\%').replace('_','\\_') + '%'
        q = q.where(or_(Ticket.ticket_number.ilike(pattern, escape='\\'), Ticket.title.ilike(pattern, escape='\\')))
    return q.order_by(Ticket.created_at.desc(), Ticket.id.desc()), params


def _status(cycle, seconds):
    if cycle is None:
        return 'NO_DATA'
    if seconds >= cycle.target_minutes * 60:
        return 'BREACHED'
    if cycle.state in ('COMPLETED', 'SUPERSEDED', 'CANCELLED'):
        return 'COMPLETED'
    if cycle.state == 'PAUSED':
        return 'PAUSED'
    if cycle.state == 'PROVISIONAL':
        return 'PROVISIONAL'
    if seconds >= cycle.target_minutes * 45:
        return 'WARNING'
    return 'ON_TRACK'


def _dataset():
    query, params = _query()
    tickets = db.session.execute(query.limit(MAX_TICKETS + 1)).scalars().all()
    truncated = len(tickets) > MAX_TICKETS
    tickets = tickets[:MAX_TICKETS]
    ids = [t.id for t in tickets]
    cycles = db.session.execute(select(IncidentSlaCycle).where(IncidentSlaCycle.ticket_id.in_(ids))
         .order_by(IncidentSlaCycle.cycle_number.desc())).scalars().all() if ids else []
    latest = {}
    for c in cycles:
        latest.setdefault((c.ticket_id, c.sla_type), c)
    teams = {t.id:t.name for t in db.session.execute(select(Team)).scalars()}
    users = {u.id:u.display_name for u in db.session.execute(select(AppUser)).scalars()}
    now = datetime.now(timezone.utc)
    rows = []
    for t in tickets:
        measures = {}
        for kind in ('RESPONSE', 'RESOLUTION'):
            c = latest.get((t.id, kind))
            seconds = _elapsed(c, now) if c else 0
            measures[kind] = {'cycle':c.cycle_number if c else None,
                'status':_status(c, seconds), 'state':c.state if c else 'NO_DATA',
                'elapsed':round(seconds/60,1), 'target':c.target_minutes if c else None,
                'percent':round(100*seconds/(c.target_minutes*60),1) if c else None,
                'completed':bool(c and c.state == 'COMPLETED'),
                'met':bool(c and c.state == 'COMPLETED' and seconds <= c.target_minutes*60)}
        rows.append({'ticket':t, 'team':teams.get(t.owning_team_id,'—'),
                     'assignee':users.get(t.assignee_id,'Unassigned'), 'response':measures['RESPONSE'],
                     'resolution':measures['RESOLUTION']})
    if params['state']:
        rows = [r for r in rows if params['state'] in (r['response']['status'],r['resolution']['status'])]
    summary = {}
    for kind in ('response', 'resolution'):
        counts = Counter(r[kind]['status'] for r in rows)
        completed = [r[kind] for r in rows if r[kind]['completed']]
        met = sum(1 for c in completed if c['met'])
        summary[kind] = {'counts':counts, 'completed':len(completed), 'met':met,
            'compliance':round(100*met/len(completed),1) if completed else None}
    by_team = defaultdict(lambda: {'incidents':0,'breached':0,'warning':0})
    for r in rows:
        item=by_team[r['team']]
        item['incidents']+=1
        item['breached']+=int(any(r[k]['status']=='BREACHED' for k in ('response','resolution')))
        item['warning']+=int(any(r[k]['status']=='WARNING' for k in ('response','resolution')))
    return rows, summary, sorted(by_team.items()), params, truncated, teams, users


@sla_analytics_bp.get('/')
@login_required
def index():
    rows, summary, by_team, filters, truncated, _, _ = _dataset()
    page = max(1, min(request.args.get('page', 1, type=int), 100000))
    per_page=25
    total=len(rows)
    all_teams=db.session.execute(select(Team).order_by(Team.name)).scalars().all()
    all_users=db.session.execute(select(AppUser).order_by(AppUser.display_name)).scalars().all()
    return render_template('sla_analytics.html', rows=rows[(page-1)*per_page:page*per_page],
        total=total, page=page, pages=max(1,(total+per_page-1)//per_page), summary=summary,
        by_team=by_team, filters=filters, truncated=truncated, all_teams=all_teams, all_users=all_users)


def _csv_safe(value):
    v='' if value is None else str(value)
    return "'"+v if v.lstrip().startswith(('=','+','-','@')) or v.startswith(('\t','\r','\n')) else v


def _export_data(rows):
    yield ['Incident','Title','Priority','Ticket Status','Team','Assignee','Created UTC',
           'Response Cycle','Response State','Response Status','Response Used (min)','Response Target (min)',
           'Resolution Cycle','Resolution State','Resolution Status','Resolution Used (min)','Resolution Target (min)']
    for r in rows:
        t=r['ticket']; a=r['response']; b=r['resolution']
        yield [t.ticket_number,t.title,t.priority_code,t.status,r['team'],r['assignee'],
            t.created_at.strftime('%Y-%m-%d %H:%M:%S') if t.created_at else '',
            a['cycle'],a['state'],a['status'],a['elapsed'],a['target'],
            b['cycle'],b['state'],b['status'],b['elapsed'],b['target']]


@sla_analytics_bp.get('/export.csv')
@login_required
def export_csv():
    rows, _, _, _, truncated, _, _ = _dataset()
    if truncated:
        abort(400, 'Too many incidents for export. Narrow the filters to 2,000 incidents or fewer.')
    buffer=io.StringIO(newline='')
    writer=csv.writer(buffer)
    for record in _export_data(rows):
        writer.writerow([_csv_safe(x) for x in record])
    return Response('\ufeff'+buffer.getvalue(),mimetype='text/csv',headers={
        'Content-Disposition':'attachment; filename="incident_sla_analytics.csv"',
        'Cache-Control':'no-store'})


@sla_analytics_bp.get('/export.xlsx')
@login_required
def export_excel():
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    rows, _, _, _, truncated, _, _ = _dataset()
    if truncated:
        abort(400, 'Too many incidents for export. Narrow the filters to 2,000 incidents or fewer.')
    wb=Workbook(); ws=wb.active; ws.title='Incident SLA'
    for i,record in enumerate(_export_data(rows),start=1):
        ws.append([_csv_safe(x) for x in record])
        if i==1:
            for cell in ws[i]:
                cell.fill=PatternFill('solid',fgColor='344B3A')
                cell.font=Font(bold=True,color='FFFFFF')
    ws.freeze_panes='A2'; ws.auto_filter.ref=ws.dimensions
    for column in ws.columns:
        letter=column[0].column_letter
        ws.column_dimensions[letter].width=min(45,max(13,max(len(str(c.value or '')) for c in list(column)[:101])+2))
    output=io.BytesIO(); wb.save(output); output.seek(0)
    response=send_file(output,as_attachment=True,download_name='incident_sla_analytics.xlsx',
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response.headers['Cache-Control']='no-store'
    return response
