"""Change draft pages and versioned API, sharing transactional validation."""
from uuid import uuid4
from datetime import datetime, timezone
import re
from flask import Blueprint, g, request, render_template, redirect, url_for, flash, abort
from sqlalchemy import select, or_, func
from sqlalchemy.exc import IntegrityError
from .auth import login_required, roles_required, csrf_check
from .extensions import db
from .models import Ticket, ChangeDetail, Team, AppUser, TicketComment, TicketAuditLog, ChangeScheduleRevision
from .account_security import active_eligible
from .change_configuration import api_access, result, payload
from .services.change_configuration_service import catalogue
from .services import change_service as svc
from .services import change_approval_service as approval
from .services import change_scheduling_service as scheduling
from .models import ChangeScheduleAcknowledgement
from .services import change_execution_service as execution
from .models.change_execution import OUTCOMES, RELATIONSHIPS
from . import change_attachments as attachments
from .services import change_dashboard_service as workspace

change_bp=Blueprint('changes',__name__,url_prefix='/changes')
api_bp=Blueprint('changes_api',__name__,url_prefix='/api/v1/changes')

@api_bp.errorhandler(svc.ChangeError)
def api_error(error):
    db.session.rollback()
    if isinstance(error,scheduling.ConflictError):
        return result(dict(conflicts=error.conflicts,conflictToken=error.token),message=str(error),status=error.status)
    return result(message=str(error),status=error.status)

@change_bp.errorhandler(svc.ChangeError)
def page_error(error):
    db.session.rollback()
    if error.status in (403,404):
        from werkzeug.exceptions import default_exceptions
        return default_exceptions[error.status](description=str(error))
    flash(str(error),'danger')
    return redirect(url_for('changes.index'))

def names():
    return {str(u.id):u.display_name for u in db.session.scalars(select(AppUser))}

def options():
    teams=list(db.session.scalars(select(Team).order_by(Team.name)))
    users=list(db.session.scalars(select(AppUser).order_by(AppUser.display_name)))
    return dict(catalogue=catalogue(),teams=teams,users=users,
                eligible={str(u.id) for u in users if active_eligible(u) and u.role in ('ADMIN','AGENT')},
                priorities=svc.PRIORITIES,types=svc.TYPES,levels=svc.LEVELS)

def listing():
    query=select(Ticket).join(ChangeDetail,ChangeDetail.ticket_id==Ticket.id).where(Ticket.ticket_type=='CHANGE_REQUEST')
    filters={k:request.args.get(k,'').strip() for k in ('q','status','changeType','priority','risk','team','assignee','category','environment','scope','metric')}
    if filters['metric'] not in workspace.METRICS:
        filters['metric'] = ''
    query = query.where(workspace.metric_condition(filters['metric'], datetime.now(timezone.utc)))
    if filters['scope']=='my':
        query=query.where(or_(Ticket.created_by==g.current_user.id,Ticket.assignee_id==g.current_user.id))
    if filters['q']:
        search=filters['q'][:250]
        query=query.where(or_(Ticket.title.icontains(search,autoescape=True),Ticket.ticket_number.icontains(search,autoescape=True)))
    for k,col in [('status',Ticket.status),('changeType',ChangeDetail.change_type),('priority',Ticket.priority_code),('risk',ChangeDetail.overall_risk)]:
        if filters[k]: query=query.where(col==filters[k])
    for k,col in [('team',Ticket.owning_team_id),('assignee',Ticket.assignee_id),('category',Ticket.category_id),('environment',ChangeDetail.environment_id)]:
        if filters[k]: query=query.where(col==svc.identifier(filters[k],k))
    page=db.paginate(query.order_by(Ticket.created_at.desc(),Ticket.id.desc()),page=max(1,request.args.get('page',1,type=int)),per_page=25,error_out=False)
    rows=[svc.snapshot(t,db.session.get(ChangeDetail,t.id)) for t in page.items]
    return rows,page,filters

def permissions(t):
    d=db.session.get(ChangeDetail,t.id)
    effective=scheduling.effective(t,d)
    editable=effective in (*svc.DRAFT,'APPROVED','SCHEDULED')
    active=editable or effective=='PENDING_APPROVAL'
    staff=g.current_user.role in ('ADMIN','AGENT')
    edit=editable and svc.editor(t,g.current_user)
    return dict(edit=edit,assessment=edit and effective in ('ASSESSMENT','APPROVED','SCHEDULED'),assign=(active or t.status=='IN_PROGRESS') and staff,
                transfer=(active or t.status=='IN_PROGRESS') and g.current_user.role=='ADMIN',comment=(active or t.status in ('IN_PROGRESS','ROLLED_BACK','REVIEW')) and staff,
                actions=approval.actions(t,g.current_user)+scheduling.schedule_actions(t,d,g.current_user)+execution.actions(t,d,g.current_user))

def approval_context(t):
    c=approval.current(t) if t.status in approval.PRE_IMPLEMENTATION else None
    errors=approval.path_errors(t,c) if t.status in ('ASSESSMENT','PENDING_APPROVAL') else []
    return dict(stage=approval.eligible_stage(t,c,g.current_user),state=c.state if c else None,
                blockers=errors,history=approval.history(t))

@change_bp.get('/my-approvals')
@login_required
def my_approvals():
    return render_template('changes/my_approvals.html',rows=approval.queue(g.current_user))

@api_bp.get('/my-approvals')
@api_access(admin=False)
def my_approvals_api():
    return result(approval.queue(g.current_user))

def workspace_scope():
    return 'all' if request.args.get('scope') == 'all' else 'my'

@change_bp.get('/workspace')
@login_required
def dashboard():
    scope = workspace_scope()
    data = workspace.dashboard(g.current_user, scope)
    queues = dict(my_changes=db.session.scalar(workspace.base_query(g.current_user, 'my').with_only_columns(func.count(Ticket.id))) or 0,
        approvals=len(approval.queue(g.current_user)),
        reviews=len(workspace.review_queue(g.current_user)),
        clarifications=len(workspace.clarification_queue(g.current_user)['pending']))
    return render_template('changes/workspace.html', scope=scope, metrics=workspace.METRICS, queues=queues, **data)

@api_bp.get('/workspace')
@api_access(admin=False)
def dashboard_api():
    return result(workspace.dashboard(g.current_user, workspace_scope()))

@change_bp.get('/my-reviews')
@login_required
def my_reviews():
    return render_template('changes/my_reviews.html', rows=workspace.review_queue(g.current_user))

@api_bp.get('/my-reviews')
@api_access(admin=False)
def my_reviews_api():
    return result(workspace.review_queue(g.current_user))

@change_bp.get('/my-clarifications')
@login_required
def my_clarifications():
    return render_template('changes/my_clarifications.html', **workspace.clarification_queue(g.current_user))

@api_bp.get('/my-clarifications')
@api_access(admin=False)
def my_clarifications_api():
    return result(workspace.clarification_queue(g.current_user))

def schedules(ticket_id):
    return [dict(revision=r.revision_number, status=r.schedule_status, plannedStartAt=svc.iso(r.planned_start_at),
                 plannedEndAt=svc.iso(r.planned_end_at), reason=r.revision_reason, createdBy=str(r.created_by),
                 createdAt=svc.iso(r.created_at),confirmedBy=str(r.confirmed_by) if r.confirmed_by else None,confirmedAt=svc.iso(r.confirmed_at)) for r in db.session.scalars(select(ChangeScheduleRevision).where(
                     ChangeScheduleRevision.ticket_id==ticket_id).order_by(ChangeScheduleRevision.revision_number.desc()))]

def acknowledgement_history(ticket_id):
    return [dict(actorId=str(a.actor_id),action=a.action_name,createdAt=svc.iso(a.created_at),conflicts=a.conflicts)
            for a in db.session.scalars(select(ChangeScheduleAcknowledgement).where(ChangeScheduleAcknowledgement.ticket_id==ticket_id).order_by(ChangeScheduleAcknowledgement.created_at.desc()))]

@change_bp.get('/calendar')
@login_required
def calendar_view():
    cal=scheduling.calendar(request.args.get('view','week'),request.args.get('date'))
    from datetime import date
    cal['padding']=date.fromisoformat(cal['first']).weekday() if cal['view']=='month' else 0
    return render_template('changes/calendar.html',cal=cal)

@change_bp.get('/calendar/export/<format>')
@roles_required('ADMIN','AGENT')
def calendar_export(format):
    import csv,io
    from flask import Response,send_file
    from .reports import _safe_cell
    if format not in ('csv','xlsx'): abort(404)
    cal=scheduling.calendar(request.args.get('view','week'),request.args.get('date'))
    if len(cal['rows'])>5000: abort(413)
    columns=['Change','Title','Type','Status','Reservation','Planned start (UK)','Planned end (UK)']
    rows=[[_safe_cell(r[k]) for k in ('number','title','changeType','status','kind','start','end')] for r in cal['rows']]
    filename='unow-change-calendar-'+cal['first']
    if format=='csv':
        output=io.StringIO()
        writer=csv.writer(output); writer.writerow(columns); writer.writerows(rows)
        return Response('\ufeff'+output.getvalue(),mimetype='text/csv; charset=utf-8',
            headers={'Content-Disposition':f'attachment; filename="{filename}.csv"','Cache-Control':'no-store'})
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill
    wb=Workbook(); ws=wb.active; ws.title='Change calendar'
    ws.append(columns)
    for cell in ws[1]: cell.fill=PatternFill('solid',fgColor='344B3A'); cell.font=Font(color='FFFFFF',bold=True)
    for row in rows: ws.append(row)
    ws.freeze_panes='A2'; ws.auto_filter.ref=ws.dimensions
    for col,width in zip('ABCDEFG',(18,45,15,22,17,28,28)): ws.column_dimensions[col].width=width
    output=io.BytesIO(); wb.save(output); output.seek(0)
    return send_file(output,as_attachment=True,download_name=filename+'.xlsx',
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

@api_bp.get('/calendar')
@api_access(admin=False)
def calendar_api():
    return result(scheduling.calendar(request.args.get('view','week'),request.args.get('date')))

def activity(ticket_id):
    comments=db.session.scalars(select(TicketComment).where(TicketComment.ticket_id==ticket_id).order_by(TicketComment.created_at.desc(),TicketComment.id.desc())).all()
    audit=db.session.scalars(select(TicketAuditLog).where(TicketAuditLog.ticket_id==ticket_id).order_by(TicketAuditLog.created_at.desc(),TicketAuditLog.id.desc())).all()
    return comments,audit

@change_bp.get('/')
@login_required
def index():
    rows,page,filters=listing()
    return render_template('changes/index.html',rows=rows,page=page,filters=filters,names=names(),metric_labels=workspace.METRICS,**options())

def core_form():
    return {k:request.form.get(k) for k in svc.CORE}

def form_version():
    return request.form.get('expectedVersion',type=int)

@change_bp.route('/new',methods=['GET','POST'])
@roles_required('ADMIN','AGENT')
def new():
    data={'priority':'MEDIUM','changeType':'NORMAL'}
    key=str(uuid4())
    if request.method=='POST':
        csrf_check()
        data=core_form()|{k:request.form.get(k) for k in ('owningTeamId','assigneeId')}
        key=request.form.get('creationKey','')
        try:
            row,_=svc.create(data,g.current_user,key)
            db.session.commit()
            flash('Change created.','success')
            return redirect(url_for('changes.detail',ticket_id=row['id']))
        except (svc.ChangeError,IntegrityError) as e:
            db.session.rollback()
            flash(str(e) if isinstance(e,svc.ChangeError) else 'Creation conflict. Please retry.','danger')
    return render_template('changes/new.html',row=data,key=key,**options())

def picker_candidates(local):
    """Resolve a London wall-clock minute without relying on the browser timezone."""
    if not isinstance(local, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}', local):
        return {}
    candidates = {}
    for offset in ('+00:00', '+01:00'):
        try:
            svc.uk_timestamp(local + offset)
            candidates[offset] = local + offset
        except svc.ChangeError:
            pass
    return candidates


def picker_timestamp(local, offset, label):
    if not local:
        return None
    candidates = picker_candidates(local)
    if not candidates:
        raise svc.ChangeError(f'{label}: select a valid UK date and time. This time may not exist during the spring clock change.')
    if offset:
        if offset not in candidates:
            raise svc.ChangeError(f'{label}: the selected GMT/BST offset is invalid. Choose Automatic or the correct offset.')
        return candidates[offset]
    if len(candidates) != 1:
        raise svc.ChangeError(f'{label}: this time occurs twice when the clocks go back. Select GMT or BST explicitly.')
    return next(iter(candidates.values()))


def picker_defaults(value):
    if not value:
        return '', ''
    local = value[:16]
    return local, value[16:] if len(picker_candidates(local)) == 2 else ''


def assessment_values(row, submitted=None):
    values = dict(row, scheduleReason='')
    for key in ('plannedStartAt', 'plannedEndAt'):
        values[key+'Local'], values[key+'Offset'] = picker_defaults(row.get(key))
    if submitted is not None:
        values.update(submitted)
        # Never reuse a newer committed version for an old, unsaved form.
        values['version'] = submitted.get('expectedVersion')
        technical, impact = values.get('technicalRisk'), values.get('businessImpact')
        values['overallRisk'] = svc.risk(technical, impact) if technical in svc.LEVELS and impact in svc.LEVELS else None
    return values


def render_detail(ticket_id, submitted=None, error=None, status=200, action_error=None, action_data=None):
    t,d=svc.record(ticket_id)
    comments,audits=activity(ticket_id)
    row=svc.snapshot(t,d)
    perms=permissions(t)
    # If permissions changed, do not present an editable form.
    if not perms['assessment']:
        submitted=None
    return render_template('changes/detail.html',row=row,permissions=perms,
        assessment=assessment_values(row,submitted),assessment_error=error,approval=approval_context(t),
        execution=execution.context(t,g.current_user),attachments=attachments.context(t,g.current_user),outcomes=OUTCOMES,relationships=RELATIONSHIPS,
        action_error=action_error,action_data=action_data or {},action_stale=bool(action_data and action_data.get('expectedVersion')!=row['version']),
        assessment_stale=submitted is not None and submitted.get('expectedVersion') != row['version'],
        readiness=svc.readiness(t,d),schedules=schedules(ticket_id),acknowledgements=acknowledgement_history(ticket_id),uk_time=svc.iso,comments=comments,audits=audits,names=names(),assessment_fields=svc.ASSESS,**options()),status


@change_bp.get('/<uuid:ticket_id>')
@login_required
def detail(ticket_id):
    return render_detail(ticket_id)

MUTATIONS={'edit':svc.edit,'assessment':svc.assessment,'assign':svc.assign,'transfer-team':svc.transfer,'actions':execution.workflow,'comments':svc.comment,'links':execution.link_mutation}
@change_bp.post('/<uuid:ticket_id>/<operation>')
@login_required
def mutate(ticket_id,operation):
    csrf_check()
    if operation not in MUTATIONS: abort(404)
    data={'expectedVersion':form_version()}
    if request.form.get('conflictToken'):
        data['conflictToken']=request.form.get('conflictToken')
    submitted=None
    if operation=='edit': data.update(core_form())
    elif operation=='assessment':
        data.update({k:request.form.get(k) for k in svc.ASSESS})
        v=data['expectedDowntimeMinutes']
        if v not in ('',None):
            try: data['expectedDowntimeMinutes']=int(v)
            except ValueError: pass
        data.update(affectedServiceIds=request.form.getlist('affectedServiceIds'),scheduleReason=request.form.get('scheduleReason'))
        # Keep original HTML values separately from the parsed service payload.
        submitted=dict(data,expectedDowntimeMinutes=request.form.get('expectedDowntimeMinutes'))
        for key in ('plannedStartAt','plannedEndAt'):
            if key+'Local' in request.form:
                submitted[key+'Local']=request.form.get(key+'Local','')
                submitted[key+'Offset']=request.form.get(key+'Offset','')
            elif key in request.form:
                # Old cached Phase 2 forms still send ISO strings with offsets.
                data[key]=request.form.get(key)
                value=data[key] or ''
                submitted[key+'Local']=value[:16]
                submitted[key+'Offset']=value[16:]
    else:
        for key in {'assign':['assigneeId','handoverReason'],'transfer-team':['owningTeamId'],'actions':['action','reason'],'comments':['commentText'],'links':[]}[operation]:
            data[key]=request.form.get(key)
        if operation=='assign' and 'handoverReason' not in request.form: data.pop('handoverReason',None)
    if operation=='actions' and data.get('action') in execution.ACTIONS:
        for key in ('rollbackResult','outcome','clarificationId','reviewSummary','reviewFindings','reviewRecommendations',*execution.FIELDS):
            if key in request.form:
                value=request.form.get(key)
                if key in ('serviceDisruption','planDeviated','followUpRequired'): value={'yes':True,'no':False}.get(value)
                if key=='actualDowntimeMinutes':
                    try: value=int(value)
                    except (ValueError,TypeError): pass
                data[key]=value
    if operation=='links':
        data.update({k:request.form.get(k) for k in ('relatedTicketNumber','relationship','removeLinkId') if k in request.form})
    try:
        if operation=='assessment':
            # Check authority/version before interpreting browser-only input.
            t,_=svc.locked(ticket_id,data,g.current_user,statuses=('ASSESSMENT','APPROVED','SCHEDULED','ON_HOLD'))
            if scheduling.effective(t,_) not in ('ASSESSMENT','APPROVED','SCHEDULED'):
                raise svc.ChangeError('Start Assessment first.',409)
            for key,label in (('plannedStartAt','Planned start'),('plannedEndAt','Planned end')):
                if key+'Local' in request.form:
                    data[key]=picker_timestamp(submitted[key+'Local'],submitted[key+'Offset'],label)
        if operation=='actions' and data.get('action') in ('CONFIRM_SCHEDULE','RESCHEDULE'):
            for key,label in (('plannedStartAt','Planned start'),('plannedEndAt','Planned end')):
                if key+'Local' in request.form:
                    data[key]=picker_timestamp(request.form.get(key+'Local'),request.form.get(key+'Offset',''),label)
                elif key in request.form: data[key]=request.form.get(key)
        MUTATIONS[operation](ticket_id,data,g.current_user)
        db.session.commit()
        flash('Change updated.','success')
    except (svc.ChangeError,IntegrityError) as e:
        db.session.rollback()
        if isinstance(e,scheduling.ConflictError):
            # Preserve the exact submitted form without putting it in session cookies.
            fields=[(key,value) for key,value in request.form.items(multi=True) if key not in ('csrf_token','conflictToken')]
            return render_template('changes/conflict_confirm.html',ticket_id=ticket_id,operation=operation,
                fields=fields,conflicts=e.conflicts,conflict_token=e.token),409
        if isinstance(e,svc.ChangeError) and e.status in (403,404): abort(e.status)
        message=str(e) if isinstance(e,svc.ChangeError) else 'Update conflict. Refresh and retry.'
        if operation=='assessment':
            return render_detail(ticket_id,submitted=submitted,error=message,status=e.status if isinstance(e,svc.ChangeError) else 409)
        if operation=='actions':
            for key in ('plannedStartAt','plannedEndAt'):
                if key+'Local' in request.form:
                    data[key+'Local']=request.form.get(key+'Local')
                    data[key+'Offset']=request.form.get(key+'Offset','')
            return render_detail(ticket_id,action_error=message,action_data=data,status=e.status if isinstance(e,svc.ChangeError) else 409)
        flash(message,'danger')
    return redirect(url_for('changes.detail',ticket_id=ticket_id))

@api_bp.route('',methods=['GET','POST'])
@api_access(admin=False)
def collection():
    if request.method=='GET':
        rows,page,_=listing()
        return result(dict(items=rows,page=page.page,total=page.total,pages=page.pages))
    row,replay=svc.create(payload(),g.current_user,request.headers.get('Idempotency-Key'))
    db.session.commit()
    return result(row,'Change already created.' if replay else 'Change created.',200 if replay else 201)

@api_bp.route('/<uuid:ticket_id>',methods=['GET','PATCH'])
@api_access(admin=False)
def item(ticket_id):
    if request.method=='PATCH':
        row=svc.edit(ticket_id,payload(),g.current_user)
        db.session.commit()
        return result(row)
    t,d=svc.record(ticket_id)
    return result(dict(svc.snapshot(t,d),permissions=permissions(t),assessmentReadiness=svc.readiness(t,d),approval=approval_context(t),scheduleHistory=schedules(ticket_id),scheduleAcknowledgements=acknowledgement_history(ticket_id),execution=execution.context(t,g.current_user),attachments=attachments.context(t,g.current_user)))

@api_bp.patch('/<uuid:ticket_id>/assessment')
@api_access(admin=False)
def assessment_api(ticket_id):
    row=svc.assessment(ticket_id,payload(),g.current_user)
    db.session.commit()
    return result(row)

@api_bp.post('/<uuid:ticket_id>/<operation>')
@api_access(admin=False)
def operation_api(ticket_id,operation):
    if operation not in ('assign','transfer-team','actions','comments','links'):
        raise svc.ChangeError('Action not found.',404)
    row=MUTATIONS[operation](ticket_id,payload(),g.current_user)
    db.session.commit()
    return result(row)

@api_bp.get('/<uuid:ticket_id>/available-actions')
@api_access(admin=False)
def available_actions(ticket_id):
    t,d=svc.record(ticket_id)
    return result(dict(permissions(t),assessmentReadiness=svc.readiness(t,d),approval=approval_context(t),execution=execution.context(t,g.current_user),attachments=attachments.context(t,g.current_user)))

@api_bp.get('/<uuid:ticket_id>/activity')
@api_access(admin=False)
def activity_api(ticket_id):
    svc.record(ticket_id)
    comments,audits=activity(ticket_id)
    return result(dict(comments=[dict(id=str(c.id),authorId=str(c.author_id),text=c.comment_text,createdAt=svc.iso(c.created_at)) for c in comments],
        audit=[dict(id=str(a.id),actorId=str(a.actor_id),action=a.action,oldValues=a.old_values,newValues=a.new_values,createdAt=svc.iso(a.created_at)) for a in audits]))

@api_bp.get('/<uuid:ticket_id>/approvals')
@api_access(admin=False)
def approval_history_api(ticket_id):
    t,_=svc.record(ticket_id)
    return result(approval_context(t))

@api_bp.post('/<uuid:ticket_id>/attachments/begin')
@api_access(admin=False)
def attachment_begin(ticket_id):
    out=attachments.begin(ticket_id,payload(),g.current_user)
    db.session.commit()
    return result(out)

@api_bp.post('/<uuid:ticket_id>/attachments/finalize')
@api_access(admin=False)
def attachment_finalize(ticket_id):
    out=attachments.finalize(ticket_id,payload(),g.current_user)
    db.session.commit()
    return result(out,status=201)

@change_bp.get('/<uuid:ticket_id>/attachments/<uuid:attachment_id>/download')
@login_required
def attachment_download(ticket_id,attachment_id):
    t,_=svc.record(ticket_id)
    a=attachments.lookup(t,attachment_id)
    try:
        response=redirect(attachments.sign_download(a.storage_path,a.original_filename))
        response.headers['Referrer-Policy']='no-referrer'
        return response
    except attachments.StorageError:
        abort(502,'Unable to retrieve attachment from private storage.')

@change_bp.post('/<uuid:ticket_id>/attachments/<uuid:attachment_id>/remove')
@login_required
def attachment_remove(ticket_id,attachment_id):
    csrf_check()
    attachments.remove(ticket_id,attachment_id,{'expectedVersion':form_version()},g.current_user)
    db.session.commit()
    flash('Attachment removed; audit history retained.','success')
    return redirect(url_for('changes.detail',ticket_id=ticket_id)+'#attachments')
