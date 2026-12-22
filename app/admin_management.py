"""Admin-only user and team administration."""
from uuid import UUID
import re
from flask import current_app
from .supabase_invites import invite_user_with_redirect, delete_auth_user, send_password_recovery, get_auth_user, SupabaseInviteError, create_auth_user, admin_set_password
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for, make_response, session
from sqlalchemy import func, select, or_
from sqlalchemy.exc import IntegrityError
from .auth import csrf_check, roles_required
from .account_security import (TEMPORARY, EMAIL, METHODS, temporary_password,
                               pending, revoke, audit, now)
from .extensions import db
from .models.identity import AppUser, Team, UserTeam
from .models.ticket import Ticket
from .models.permissions import UserPermission
from .services.permission_service import set_permissions

admin_bp = Blueprint('management', __name__, url_prefix='/admin')


def _uuid(value):
    try:
        return UUID(value)
    except (TypeError, ValueError, AttributeError):
        abort(400, 'Invalid identifier')


def _fail(message, endpoint):
    db.session.rollback()
    flash(message, 'danger')
    return redirect(url_for(endpoint))


@admin_bp.get('/users')
@roles_required('ADMIN')
def users():
    records = db.session.execute(select(AppUser).where(AppUser.activation_status != "DELETED").order_by(AppUser.username)).scalars().all()
    teams = db.session.execute(select(Team).order_by(Team.name)).scalars().all()
    memberships = db.session.execute(select(UserTeam)).scalars().all()
    by_user = {}
    for item in memberships:
        by_user.setdefault(item.user_id, set()).add(item.team_id)
    by_permission = {}
    for item in db.session.scalars(select(UserPermission)):
        by_permission.setdefault(item.user_id, set()).add(item.permission_code)
    return render_template('manage_users.html', users=records, teams=teams, by_user=by_user, by_permission=by_permission)


@admin_bp.post('/users/create')
@roles_required('ADMIN')
def create_user():
    csrf_check()
    username = request.form.get('username', '').strip()
    email = request.form.get('email', '').strip().lower()
    display_name = request.form.get('display_name', '').strip()
    role = request.form.get('role', 'VIEWER')
    auth_id = request.form.get('auth_user_id', '').strip()
    if not username or not email or '@' not in email or not display_name or role not in ('ADMIN', 'AGENT', 'VIEWER'):
        return _fail('Enter valid user details and role.', 'management.users')
    if not auth_id:
        return _fail('Create the user in Supabase Auth first, then provide their Auth UID.', 'management.users')
    auth_uuid = _uuid(auth_id)
    try:
        remote = get_auth_user(auth_uuid)
        if not remote or str(remote.get('email', '')).lower() != email or not remote.get('email_confirmed_at'):
            return _fail('Auth account must exist with a matching confirmed email.', 'management.users')
    except SupabaseInviteError:
        return _fail('Unable to verify Supabase account.', 'management.users')
    user = AppUser(username=username, email=email, display_name=display_name,
                   role=role, auth_user_id=auth_uuid, is_active=True, activation_status="ACTIVE")
    db.session.add(user)
    try:
        db.session.flush()
        audit(user, g.current_user.id, 'AUTH_ACCOUNT_LINKED')
        db.session.commit()
    except IntegrityError:
        return _fail('Username, email or Auth UID already exists.', 'management.users')
    flash('User linked. They can sign in using their Supabase Auth password.', 'success')
    return redirect(url_for('management.users'))


@admin_bp.post('/users/invite')
@roles_required('ADMIN')
def invite_new_user():
    csrf_check()
    username = request.form.get('username', '').strip()
    email = request.form.get('email', '').strip().lower()
    display_name = request.form.get('display_name', '').strip()
    role = request.form.get('role', 'VIEWER')
    if (not re.fullmatch(r'[A-Za-z0-9_.-]{3,80}', username) or
            len(email) > 254 or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email) or
            not 1 <= len(display_name) <= 150 or role not in ('ADMIN', 'AGENT', 'VIEWER')):
        return _fail('Enter a valid username, email, display name and role.', 'management.users')
    team_values = request.form.getlist('team_ids')
    selected = {_uuid(value) for value in team_values}
    if selected:
        active = set(db.session.execute(select(Team.id).where(Team.id.in_(selected), Team.is_active.is_(True))).scalars())
        if selected != active:
            return _fail('Choose only active teams.', 'management.users')
    duplicate = db.session.execute(select(AppUser.id).where(
        (func.lower(AppUser.email) == email) | (func.lower(AppUser.username) == username.lower())
    ).limit(1)).first()
    if duplicate:
        return _fail('Username or email is already registered.', 'management.users')
    method = request.form.get('activation_method', EMAIL)
    if method not in METHODS:
        abort(400, 'Unknown creation method')
    if not current_app.config.get('SUPABASE_SECRET_KEY'):
        return _fail('Account provisioning service is not configured.', 'management.users')
    password = temporary_password() if method == TEMPORARY else None
    requested = now()
    try:
        result = create_auth_user(email, password) if password else invite_user_with_redirect(email)
        auth_id = UUID(str(result['id']))
    except (SupabaseInviteError, KeyError, ValueError, TypeError) as exc:
        current_app.logger.warning('Account provisioning failed: %s', type(exc).__name__)
        return _fail('Unable to create this user. Check Supabase Auth and, for email invitations, mail rate limits.', 'management.users')
    user = AppUser(username=username, email=email, display_name=display_name,
                   role=role, auth_user_id=auth_id, is_active=False, activation_status="PENDING_ACTIVATION",
                   activation_requested_at=requested)
    pending(user, method, requested)
    db.session.add(user)
    try:
        db.session.flush()
        for team_id in selected:
            db.session.add(UserTeam(user_id=user.id, team_id=team_id))
        audit(user, g.current_user.id, "USER_CREATED", method)
        db.session.commit()
    except Exception:
        db.session.rollback()
        # Best effort compensation for a user created by the invitation API.
        try:
            delete_auth_user(auth_id)
        except SupabaseInviteError:
            current_app.logger.error('Orphaned Supabase invite requires manual reconciliation for auth user %s', auth_id)
        return _fail('User provisioning could not be saved. Check server logs before retrying.', 'management.users')
    if password:
        return _show_temporary(user, password)
    flash('Invitation requested. The user can set a password using their email link.', 'success')
    return redirect(url_for('management.users'))


@admin_bp.post('/users/<user_id>/update')
@roles_required('ADMIN')
def update_user(user_id):
    csrf_check()
    role = request.form.get('role')
    status_choice = request.form.get('is_active')
    if status_choice not in ('0', '1', 'KEEP'):
        abort(400)
    if role not in ('ADMIN', 'AGENT', 'VIEWER'):
        abort(400)
    # Lock all active administrators to serialize last-admin protection.
    active_admins = db.session.execute(select(AppUser).where(AppUser.role == 'ADMIN', AppUser.is_active.is_(True)).order_by(AppUser.id).with_for_update()).scalars().all()
    user = db.session.execute(select(AppUser).where(AppUser.id == _uuid(user_id)).with_for_update()).scalar_one_or_none()
    if user is None:
        abort(404)
    active = user.is_active if status_choice == 'KEEP' else status_choice == '1'
    if user.role == 'ADMIN' and user.is_active and (role != 'ADMIN' or not active) and len(active_admins) <= 1:
        return _fail('The last active administrator cannot be removed or demoted.', 'management.users')
    if status_choice == '0':
        assigned = db.session.execute(select(Ticket.id).where(Ticket.assignee_id == user.id, Ticket.status.notin_(['CLOSED', 'CANCELLED', 'COMPLETED']), or_(Ticket.ticket_type != 'CHANGE_REQUEST', Ticket.status.notin_(['ROLLED_BACK', 'REVIEW']))).limit(1)).first()
        if assigned:
            return _fail('Reassign active tickets before deactivating this user.', 'management.users')
    if user.activation_status == 'DELETED':
        return _fail('Deleted users cannot be edited.', 'management.users')
    if active and not user.is_active:
        return _fail('Use the activation options. Access remains disabled until password setup.', 'management.users')
    if role == 'VIEWER':
        set_permissions(user.id, [], g.current_user.id)
    user.role = role
    if status_choice == '0':
        revoke(user)
        audit(user, g.current_user.id, 'USER_DEACTIVATED')
    db.session.commit()
    flash('User updated.', 'success')
    return redirect(url_for('management.users'))


@admin_bp.post('/users/<user_id>/delete')
@roles_required('ADMIN')
def delete_user(user_id):
    """Revoke local access first; delete Supabase identity second.

    A failed remote deletion leaves the account inactive for a safe retry.
    Historical application records are retained.
    """
    csrf_check()
    user_uuid = _uuid(user_id)
    if user_uuid == g.current_user.id:
        return _fail('You cannot delete your own account.', 'management.users')
    if request.form.get('confirm_email', '').strip().lower() != request.form.get('expected_email', '').strip().lower():
        return _fail('Email confirmation did not match.', 'management.users')

    # Serialize administrator changes to protect the last active administrator.
    active_admins = db.session.execute(
        select(AppUser).where(AppUser.role == 'ADMIN', AppUser.is_active.is_(True))
        .order_by(AppUser.id).with_for_update()
    ).scalars().all()
    user = db.session.execute(select(AppUser).where(AppUser.id == user_uuid).with_for_update()).scalar_one_or_none()
    if user is None:
        abort(404)
    if request.form.get('expected_email', '').strip().lower() != user.email.lower():
        return _fail('User details changed. Please confirm again.', 'management.users')
    if user.role == 'ADMIN' and user.is_active and len(active_admins) <= 1:
        return _fail('The last active administrator cannot be deleted.', 'management.users')
    if db.session.execute(select(Ticket.id).where(
        Ticket.assignee_id == user.id,
        Ticket.status.notin_(['CLOSED', 'CANCELLED', 'COMPLETED'])
    ).limit(1)).first():
        return _fail('Reassign all active incidents and service requests before deletion.', 'management.users')
    if user.auth_user_id is None:
        return _fail('This user has already been removed from Supabase Authentication.', 'management.users')
    auth_id = user.auth_user_id
    actor_id = g.current_user.id
    # Commit revocation before calling external API. Never restore access on API failure.
    revoke(user)
    version = user.session_version
    audit(user, actor_id, "USER_DELETE_REQUESTED")
    db.session.commit()
    user = db.session.execute(select(AppUser).where(AppUser.id == user_uuid).with_for_update()).scalar_one()
    if user.session_version != version or user.activation_status != "INACTIVE":
        return _fail("Account changed during deletion. Please retry.", "management.users")
    try:
        delete_auth_user(auth_id)
    except SupabaseInviteError as exc:
        audit(user, actor_id, 'USER_DELETE_FAILED')
        db.session.commit()
        current_app.logger.error('Supabase Auth deletion failed for application user %s: %s', user_uuid, type(exc).__name__)
        flash('Application access disabled, but Supabase Auth deletion failed. Retry Delete User or contact an administrator.', 'danger')
        return redirect(url_for('management.users'))
    # Auth is now gone. Mark the app record as no longer linked to a live identity.
    try:
        user.auth_user_id = None
        user.activation_status = "DELETED"
        audit(user, actor_id, "USER_DELETED")
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.error('Supabase Auth deleted but local identity cleanup failed for application user %s', user_uuid)
        flash('Supabase account deleted, but local cleanup needs administrator reconciliation. Access remains disabled.', 'warning')
        return redirect(url_for('management.users'))
    current_app.logger.info('Administrator %s removed Supabase identity for application user %s', g.current_user.id, user_uuid)
    flash('User removed from Supabase Authentication. Historical application records were preserved.', 'success')
    return redirect(url_for('management.users'))


def _show_temporary(user, password):
    # Immediate POST response only: never flash, store in session, log or persist.
    # Invalidate the submitted CSRF token so refresh cannot regenerate a password.
    session.pop("csrf", None)
    response = make_response(render_template('temporary_password.html', user=user, password=password))
    response.headers['Cache-Control'] = 'no-store, private, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@admin_bp.post('/users/<user_id>/activate')
@roles_required('ADMIN')
def activate_user(user_id):
    csrf_check()
    return _provision_existing(user_id, reset=False)


@admin_bp.post('/users/<user_id>/reset-password')
@roles_required('ADMIN')
def reset_user_password(user_id):
    csrf_check()
    return _provision_existing(user_id, reset=True)


def _provision_existing(user_id, reset):
    method = request.form.get('activation_method', EMAIL)
    if method not in METHODS:
        abort(400, 'Unknown activation method')
    actor_id = g.current_user.id
    target_id = _uuid(user_id)
    if target_id == actor_id:
        return _fail('Another administrator must reset your account.', 'management.users')
    if not current_app.config.get('SUPABASE_SECRET_KEY'):
        return _fail('Account provisioning service is not configured.', 'management.users')
    admins = db.session.execute(select(AppUser).where(
        AppUser.role == 'ADMIN', AppUser.is_active.is_(True)
    ).order_by(AppUser.id).with_for_update()).scalars().all()
    user = db.session.execute(select(AppUser).where(AppUser.id == target_id).with_for_update()).scalar_one_or_none()
    if not user:
        abort(404)
    if user.activation_status == 'DELETED':
        return _fail('Deleted users cannot be reactivated.', 'management.users')
    if reset != bool(user.is_active):
        return _fail('Account status changed; open Manage user again.', 'management.users')
    if user.role == 'ADMIN' and user.is_active and len(admins) <= 1:
        return _fail('The last active administrator cannot be reset.', 'management.users')
    # Verify identity before revoking access; never take over an unrelated email.
    try:
        remote = get_auth_user(user.auth_user_id) if user.auth_user_id else None
        if remote and (str(remote.get('email', '')).lower() != user.email.lower()
                       or str(remote.get('id')) != str(user.auth_user_id)):
            return _fail('Supabase identity does not match. Check the linked account.', 'management.users')
    except SupabaseInviteError:
        return _fail('Unable to verify Supabase account. Try again later.', 'management.users')
    if reset and not remote:
        return _fail('The active user has no matching Supabase identity. Contact an administrator.', 'management.users')

    # Commit revoked state before any remote password mutation. Re-lock and verify
    # the version to serialize provisioning against other account changes.
    revoke(user)
    action = 'PASSWORD_RESET' if reset else 'USER_ACTIVATION'
    version = user.session_version
    audit(user, actor_id, action + '_STARTED', method)
    db.session.commit()
    user = db.session.execute(select(AppUser).where(AppUser.id == target_id).with_for_update()).scalar_one()
    if user.session_version != version or user.activation_status != 'INACTIVE':
        return _fail('Account was changed by another administrator. Please retry.', 'management.users')
    requested = now()
    password = temporary_password() if method == TEMPORARY else None
    new_identity = None
    try:
        if remote:
            # Rotate the previous password even for email recovery, invalidating its use.
            admin_set_password(user.auth_user_id, password or temporary_password(), confirm_email=(method == TEMPORARY))
            if method == EMAIL:
                send_password_recovery(user.email)
        else:
            result = create_auth_user(user.email, password) if password else invite_user_with_redirect(user.email)
            new_identity = UUID(str(result['id']))
            user.auth_user_id = new_identity
    except (SupabaseInviteError, KeyError, ValueError, TypeError):
        audit(user, actor_id, action + '_FAILED', method)
        db.session.commit()
        flash('Provisioning failed. Application access is disabled; use Activate account to retry. Check Supabase Auth logs.', 'danger')
        return redirect(url_for('management.users'))
    pending(user, method, requested)
    audit(user, actor_id, action + '_REQUESTED', method)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        # Best effort fail-closed if the remote mutation landed but local commit failed.
        try:
            fresh = db.session.execute(select(AppUser).where(AppUser.id == target_id).with_for_update()).scalar_one()
            if fresh.session_version == version and fresh.activation_status == 'INACTIVE':
                if new_identity:
                    fresh.auth_user_id = new_identity
                audit(fresh, actor_id, action + '_FAILED', method)
                db.session.commit()
            else:
                db.session.rollback()
        except Exception:
            db.session.rollback()
            current_app.logger.error('Account provisioning requires manual reconciliation for user %s', target_id)
        return _fail('Account provisioning could not be saved. Contact an administrator before retrying.', 'management.users')
    if password:
        return _show_temporary(user, password)
    flash('Activation email requested. The account stays pending until password setup is completed.', 'success')
    return redirect(url_for('management.users'))


@admin_bp.post('/users/<user_id>/teams')
@roles_required('ADMIN')
def update_memberships(user_id):
    csrf_check()
    user_uuid = _uuid(user_id)
    if db.session.get(AppUser, user_uuid) is None:
        abort(404)
    selected = {_uuid(value) for value in request.form.getlist('team_ids')}
    if selected:
        valid = set(db.session.execute(select(Team.id).where(Team.id.in_(selected), Team.is_active.is_(True))).scalars())
        if selected != valid:
            abort(400, 'Only active teams may be selected')
    existing = db.session.execute(select(UserTeam).where(UserTeam.user_id == user_uuid)).scalars().all()
    for membership in existing:
        if membership.team_id not in selected:
            db.session.delete(membership)
    current = {m.team_id for m in existing}
    for team_id in selected - current:
        db.session.add(UserTeam(user_id=user_uuid, team_id=team_id))
    db.session.commit()
    flash('Team memberships updated.', 'success')
    return redirect(url_for('management.users'))


@admin_bp.get('/teams')
@roles_required('ADMIN')
def teams():
    records = db.session.execute(select(Team).order_by(Team.name)).scalars().all()
    counts = dict(db.session.execute(select(UserTeam.team_id, func.count(UserTeam.user_id)).group_by(UserTeam.team_id)).all())
    return render_template('manage_teams.html', teams=records, counts=counts)


@admin_bp.post('/teams/create')
@roles_required('ADMIN')
def create_team():
    csrf_check()
    name = request.form.get('name', '').strip()
    description = request.form.get('description', '').strip()
    if not name or len(name) > 120:
        return _fail('Enter a team name (up to 120 characters).', 'management.teams')
    db.session.add(Team(name=name, description=description, is_active=True))
    try:
        db.session.commit()
    except IntegrityError:
        return _fail('A team with that name already exists.', 'management.teams')
    flash('Team created.', 'success')
    return redirect(url_for('management.teams'))


@admin_bp.post('/teams/<team_id>/update')
@roles_required('ADMIN')
def update_team(team_id):
    csrf_check()
    team = db.session.get(Team, _uuid(team_id))
    if team is None:
        abort(404)
    name = request.form.get('name', '').strip()
    if not name or len(name) > 120:
        return _fail('Enter a valid team name.', 'management.teams')
    new_active = request.form.get('is_active') == '1'
    if not new_active and team.is_active:
        open_ticket = db.session.execute(select(Ticket.id).where(Ticket.owning_team_id == team.id, Ticket.status.notin_(['CLOSED', 'CANCELLED', 'COMPLETED'])).limit(1)).first()
        if open_ticket:
            return _fail('Transfer active tickets before deactivating this team.', 'management.teams')
    team.name = name
    team.description = request.form.get('description', '').strip()
    team.is_active = new_active
    try:
        db.session.commit()
    except IntegrityError:
        return _fail('A team with that name already exists.', 'management.teams')
    flash('Team updated.', 'success')
    return redirect(url_for('management.teams'))
