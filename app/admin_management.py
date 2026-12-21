"""Admin-only user and team administration. No schema changes."""
from uuid import UUID
from datetime import datetime, timezone
import re
from flask import current_app
from .supabase_invites import invite_user_with_redirect, delete_auth_user, send_password_recovery, get_auth_user, SupabaseInviteError
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from .auth import csrf_check, roles_required
from .extensions import db
from .models.identity import AppUser, Team, UserTeam
from .models.ticket import Ticket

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
    return render_template('manage_users.html', users=records, teams=teams, by_user=by_user)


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
    user = AppUser(username=username, email=email, display_name=display_name,
                   role=role, auth_user_id=auth_uuid, is_active=True, activation_status="ACTIVE")
    db.session.add(user)
    try:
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
    if not current_app.config.get('SUPABASE_SECRET_KEY'):
        return _fail('Invitation service is not configured. Contact the application operator.', 'management.users')
    try:
        result = invite_user_with_redirect(email)
        auth_id = UUID(str(result['id']))
    except (SupabaseInviteError, KeyError, ValueError, TypeError) as exc:
        current_app.logger.warning('Invitation failed: %s', type(exc).__name__)
        return _fail('Unable to invite this user. Check Supabase Auth and email settings.', 'management.users')
    user = AppUser(username=username, email=email, display_name=display_name,
                   role=role, auth_user_id=auth_id, is_active=False, activation_status="PENDING_ACTIVATION",
                   activation_requested_at=datetime.now(timezone.utc))
    db.session.add(user)
    try:
        db.session.flush()
        for team_id in selected:
            db.session.add(UserTeam(user_id=user.id, team_id=team_id))
        db.session.commit()
    except Exception:
        db.session.rollback()
        # Best effort compensation for a user created by the invitation API.
        try:
            delete_auth_user(auth_id)
        except SupabaseInviteError:
            current_app.logger.error('Orphaned Supabase invite requires manual reconciliation for auth user %s', auth_id)
        return _fail('User invitation could not be saved. Check server logs before retrying.', 'management.users')
    flash('Invitation requested. The user can set a password using their email link.', 'success')
    return redirect(url_for('management.users'))


@admin_bp.post('/users/<user_id>/update')
@roles_required('ADMIN')
def update_user(user_id):
    csrf_check()
    user = db.session.get(AppUser, _uuid(user_id))
    if user is None:
        abort(404)
    role = request.form.get('role')
    active = request.form.get('is_active') == '1'
    if role not in ('ADMIN', 'AGENT', 'VIEWER'):
        abort(400)
    # Lock all active administrators to serialize last-admin protection.
    active_admins = db.session.execute(select(AppUser).where(AppUser.role == 'ADMIN', AppUser.is_active.is_(True)).with_for_update()).scalars().all()
    if user.role == 'ADMIN' and user.is_active and (role != 'ADMIN' or not active) and len(active_admins) <= 1:
        return _fail('The last active administrator cannot be removed or demoted.', 'management.users')
    if not active:
        assigned = db.session.execute(select(Ticket.id).where(Ticket.assignee_id == user.id, Ticket.status.notin_(['CLOSED', 'CANCELLED', 'COMPLETED'])).limit(1)).first()
        if assigned:
            return _fail('Reassign active tickets before deactivating this user.', 'management.users')
    if user.activation_status == 'DELETED':
        return _fail('Deleted users cannot be edited.', 'management.users')
    if active and not user.is_active:
        return _fail('Use Activate & Send Invite. Access remains disabled until password setup.', 'management.users')
    user.role = role
    if not active:
        user.is_active = False
        user.activation_status = 'INACTIVE'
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
    # Commit revocation before calling external API. Never restore access on API failure.
    user.is_active = False
    user.activation_status = "INACTIVE"
    db.session.commit()
    try:
        delete_auth_user(auth_id)
    except SupabaseInviteError as exc:
        current_app.logger.error('Supabase Auth deletion failed for application user %s: %s', user_uuid, type(exc).__name__)
        flash('Application access disabled, but Supabase Auth deletion failed. Retry Delete User or contact an administrator.', 'danger')
        return redirect(url_for('management.users'))
    # Auth is now gone. Mark the app record as no longer linked to a live identity.
    try:
        user = db.session.get(AppUser, user_uuid)
        user.auth_user_id = None
        user.activation_status = "DELETED"
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.error('Supabase Auth deleted but local identity cleanup failed for application user %s', user_uuid)
        flash('Supabase account deleted, but local cleanup needs administrator reconciliation. Access remains disabled.', 'warning')
        return redirect(url_for('management.users'))
    current_app.logger.info('Administrator %s removed Supabase identity for application user %s', g.current_user.id, user_uuid)
    flash('User removed from Supabase Authentication. Historical application records were preserved.', 'success')
    return redirect(url_for('management.users'))


@admin_bp.post('/users/<user_id>/activate')
@roles_required('ADMIN')
def activate_user(user_id):
    """Invite or recover Auth identity; never grant login before password setup."""
    csrf_check()
    user = db.session.execute(select(AppUser).where(AppUser.id == _uuid(user_id)).with_for_update()).scalar_one_or_none()
    if user is None:
        abort(404)
    if user.activation_status == 'DELETED':
        return _fail('Deleted users cannot be reactivated.', 'management.users')
    if user.is_active:
        return _fail('User is already active.', 'management.users')
    if user.auth_user_id:
        try:
            remote = get_auth_user(user.auth_user_id)
        except SupabaseInviteError:
            return _fail('Unable to verify Supabase account. Try again later.', 'management.users')
        if remote and str(remote.get('email', '')).lower() != user.email.lower():
            return _fail('Supabase identity email does not match. Contact an administrator.', 'management.users')
    else:
        remote = None
    try:
        if remote:
            send_password_recovery(user.email)
        else:
            result = invite_user_with_redirect(user.email)
            new_id = UUID(str(result['id']))
            user.auth_user_id = new_id
    except (SupabaseInviteError, KeyError, ValueError, TypeError):
        return _fail('Unable to send activation email. Check Supabase Auth logs and rate limits.', 'management.users')
    user.is_active = False
    user.activation_status = 'PENDING_ACTIVATION'
    user.activation_requested_at = datetime.now(timezone.utc)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.error('Activation email sent but local state update failed for user %s', user_id)
        return _fail('Email may have been sent but account update failed. Contact an administrator.', 'management.users')
    flash('Activation email requested. User stays inactive until password setup is complete.', 'success')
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
