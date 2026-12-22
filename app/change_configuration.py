"""Admin-only Change master data and permission configuration."""
from functools import wraps
from hmac import compare_digest
from uuid import UUID
from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from .auth import roles_required, csrf_check
from .extensions import db
from .models.catalog import TicketCategory, TicketSubcategory
from .models.identity import AppUser
from .models.permissions import UserPermissionHistory
from .services.change_configuration_service import MASTER_MODELS, catalogue, save_configuration, serialise
from .services.permission_service import permission_codes, set_permissions, effective_permissions

config_bp = Blueprint('change_configuration', __name__, url_prefix='/admin/change-configuration')
api_bp = Blueprint('change_configuration_api', __name__, url_prefix='/api/v1')


def result(data=None, message='Success.', status=200):
    body = {'status': status < 400, 'statusCode': status, 'message': message}
    if data is not None:
        body['data'] = data
    return jsonify(body), status


def api_access(admin=True):
    def decorate(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not g.current_user:
                return result(message='Authentication required.', status=401)
            if admin and g.current_user.role != 'ADMIN':
                return result(message='Permission denied.', status=403)
            if request.method not in ('GET','HEAD','OPTIONS'):
                expected, supplied = session.get('csrf'), request.headers.get('X-CSRF-Token')
                if not expected or not supplied or not compare_digest(str(expected).encode('utf-8'), str(supplied).encode('utf-8')):
                    return result(message='Invalid CSRF token.', status=400)
            try:
                return view(*args, **kwargs)
            except LookupError as e:
                db.session.rollback()
                return result(message=str(e), status=404)
            except ValueError as e:
                db.session.rollback()
                return result(message=str(e), status=422)
            except IntegrityError:
                db.session.rollback()
                return result(message='Configuration conflicts with an existing record.', status=409)
        return wrapped
    return decorate


def payload():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValueError('Expected a JSON object.')
    return data


@config_bp.get('/')
@roles_required('ADMIN')
def index():
    return render_template('changes/configuration.html')


@config_bp.get('/<section>')
@roles_required('ADMIN')
def section(section):
    if section not in ('categories', 'environments', 'services'):
        abort(404)
    return render_template('changes/catalogue.html', section=section, catalogue=catalogue())


def model_for(section):
    if section == 'categories':
        return TicketCategory
    if section == 'subcategories':
        return TicketSubcategory
    if section in MASTER_MODELS:
        return MASTER_MODELS[section]
    raise LookupError('Configuration type not found.')


@config_bp.post('/<section>/save')
@roles_required('ADMIN')
def save_form(section):
    csrf_check()
    target = 'categories' if section == 'subcategories' else section
    if target not in ('categories','environments','services'):
        abort(404)
    try:
        data = {'name': request.form.get('name'), 'isActive': request.form.get('is_active') == '1'}
        if request.form.get('is_active') not in ('0','1'):
            raise ValueError('Choose a valid status.')
        if section in MASTER_MODELS:
            data['description'] = request.form.get('description')
        record_id = UUID(request.form['id']) if request.form.get('id') else None
        parent_id = UUID(request.form['category_id']) if request.form.get('category_id') else None
        row = save_configuration(model_for(section), data, g.current_user.id, record_id, parent_id)
        db.session.commit()
        flash('Configuration saved.', 'success')
    except (ValueError, LookupError) as e:
        db.session.rollback()
        flash(str(e), 'danger')
    except IntegrityError:
        db.session.rollback()
        flash('Configuration conflicts with an existing record.', 'danger')
    return redirect(url_for('change_configuration.section', section=target))


@api_bp.get('/changes/configuration')
@api_access(admin=False)
def active_catalogue():
    return result(catalogue(active_only=True))


@api_bp.route('/admin/change-<section>', methods=['GET','POST'])
@api_access()
def configurations(section):
    if section not in ('categories','environments','services'):
        raise LookupError('Configuration type not found.')
    if request.method == 'GET':
        data = catalogue()
        return result({'categories': data['categories'], 'subcategories': data['subcategories']} if section == 'categories' else data[section])
    row = save_configuration(model_for(section), payload(), g.current_user.id)
    response = serialise(row)
    db.session.commit()
    return result(response, 'Configuration created.', 201)


@api_bp.patch('/admin/change-<section>/<uuid:record_id>')
@api_access()
def update_configuration(section, record_id):
    row = save_configuration(model_for(section), payload(), g.current_user.id, record_id)
    response = serialise(row)
    db.session.commit()
    return result(response, 'Configuration updated.')


@api_bp.post('/admin/change-categories/<uuid:category_id>/subcategories')
@api_access()
def create_subcategory(category_id):
    row = save_configuration(TicketSubcategory, payload(), g.current_user.id, category_id=category_id)
    response = serialise(row)
    db.session.commit()
    return result(response, 'Subcategory created.', 201)


def permission_user(user_id):
    user = db.session.get(AppUser, user_id)
    if user is None or user.activation_status == 'DELETED':
        raise LookupError('User not found.')
    return user


@api_bp.route('/admin/users/<uuid:user_id>/change-permissions', methods=['GET','PUT'])
@api_access()
def permissions(user_id):
    user = permission_user(user_id)
    if request.method == 'PUT':
        data = payload()
        if set(data) != {'permissions'} or not isinstance(data['permissions'], list):
            raise ValueError('Supply the complete permissions list.')
        set_permissions(user_id, data['permissions'], g.current_user.id)
        db.session.commit()
    return result({'userId': str(user_id), 'permissions': sorted(permission_codes(user_id)),
                   'effectivePermissions': sorted(effective_permissions(user))})


@api_bp.get('/admin/users/<uuid:user_id>/change-permissions/history')
@api_access()
def permission_history(user_id):
    permission_user(user_id)
    rows = db.session.scalars(select(UserPermissionHistory).where(UserPermissionHistory.user_id == user_id)
                             .order_by(UserPermissionHistory.created_at.desc(), UserPermissionHistory.id.desc())).all()
    return result([{'id': str(r.id), 'permissionCode': r.permission_code, 'action': r.action,
                    'actorId': str(r.actor_id), 'createdAt': r.created_at.isoformat()} for r in rows])


@config_bp.post('/users/<uuid:user_id>/permissions')
@roles_required('ADMIN')
def permissions_form(user_id):
    csrf_check()
    try:
        set_permissions(user_id, request.form.getlist('permissions'), g.current_user.id)
        db.session.commit()
        flash('Change approval permissions saved.', 'success')
    except (ValueError, LookupError) as e:
        db.session.rollback()
        flash(str(e), 'danger')
    except IntegrityError:
        db.session.rollback()
        flash('Permission update conflicted. Please retry.', 'danger')
    return redirect(url_for('management.users'))


@config_bp.get('/users/<uuid:user_id>/history')
@roles_required('ADMIN')
def history_page(user_id):
    try:
        user = permission_user(user_id)
    except LookupError:
        abort(404)
    rows = db.session.execute(select(UserPermissionHistory, AppUser.display_name)
        .join(AppUser, AppUser.id == UserPermissionHistory.actor_id)
        .where(UserPermissionHistory.user_id == user_id)
        .order_by(UserPermissionHistory.created_at.desc(), UserPermissionHistory.id.desc())).all()
    return render_template('changes/permission_history.html', user=user, rows=rows)
