"""Server-side Supabase password authentication and local session controls.

Never store Supabase access/refresh tokens in Flask's client-side cookie.
"""
import json
import base64
import binascii
import secrets
from datetime import datetime, timezone
from functools import wraps
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID
from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for, abort
from sqlalchemy import func, or_, select
from .extensions import db
from .models.identity import AppUser
from .supabase_invites import auth_user_from_token, set_password, SupabaseInviteError
from .account_security import (active_eligible, temporary_eligible, activate, audit,
                               password_valid, now, utc, EMAIL, TEMPORARY)

auth_bp = Blueprint('auth', __name__)

def _supabase_password_login(email, password):
    url = current_app.config['SUPABASE_URL']
    key = current_app.config['SUPABASE_ANON_KEY']
    if not url or not key:
        current_app.logger.error('Supabase authentication is not configured')
        return None
    payload = json.dumps({'email': email, 'password': password}).encode('utf-8')
    req = Request(url + '/auth/v1/token?grant_type=password', data=payload,
                  headers={'apikey': key, 'Content-Type': 'application/json'}, method='POST')
    try:
        with urlopen(req, timeout=12) as response:
            return json.load(response)
    except HTTPError as error:
        if error.code not in (400, 401, 403, 422):
            current_app.logger.warning('Supabase auth HTTP error %s', error.code)
        return None
    except (URLError, TimeoutError, ValueError) as error:
        current_app.logger.warning('Supabase auth unavailable: %s', type(error).__name__)
        return None

def csrf_token():
    if 'csrf' not in session:
        session['csrf'] = secrets.token_urlsafe(32)
    return session['csrf']

def csrf_check():
    expected = session.get('csrf')
    supplied = request.form.get('csrf_token')
    if not expected or not supplied or not secrets.compare_digest(str(expected), str(supplied)):
        abort(400, 'Invalid form token')

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.current_user is None:
            return redirect(url_for('auth.change_password' if session.get('setup_user_id') else 'auth.login'))
        return view(*args, **kwargs)
    return wrapped

def roles_required(*roles):
    def decorate(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.current_user.role not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorate

@auth_bp.before_app_request
def load_session_user():
    g.current_user = None
    if request.endpoint == 'static':
        return
    user_id = session.get('user_id')
    if not user_id:
        return
    now = int(datetime.now(timezone.utc).timestamp())
    last_seen = session.get('last_seen', 0)
    if now - last_seen > current_app.config['SESSION_TIMEOUT_MINUTES'] * 60:
        session.clear()
        flash('Your session expired. Please sign in again.', 'warning')
        return
    try:
        user = db.session.get(AppUser, UUID(user_id))
    except (ValueError, TypeError):
        user = None
    if (not active_eligible(user) or str(user.auth_user_id) != session.get('auth_user_id')
            or user.session_version != session.get('session_version', 0)):
        session.clear()
        return
    g.current_user = user
    # Read-only background dashboard refresh must not keep an idle session alive.
    passive = (request.method == 'GET'
        and request.endpoint in ('main.dashboard','changes.dashboard','changes.my_approvals',
                                 'changes.my_reviews','changes.my_clarifications')
        and request.headers.get('X-UNow-Background-Refresh') == '1')
    if not passive:
        session['last_seen'] = now

@auth_bp.get('/login')
def login():
    if g.current_user:
        return redirect(url_for('main.dashboard'))
    if session.get('setup_user_id'):
        return redirect(url_for('auth.change_password'))
    return render_template('login.html')

@auth_bp.post('/login')
def login_submit():
    csrf_check()
    identifier = request.form.get('identifier', '').strip()
    password = request.form.get('password', '')
    if not identifier or not password:
        flash('Enter your username/email and password.', 'danger')
        return redirect(url_for('auth.login'))
    if len(identifier) > 254 or len(password) > 1024:
        return _login_error()
    user = db.session.execute(select(AppUser).where(
        or_(func.lower(AppUser.username) == identifier.lower(),
            func.lower(AppUser.email) == identifier.lower())
    ).with_for_update()).scalars().first()
    if not active_eligible(user) and not temporary_eligible(user):
        return _login_error()
    auth_data = _supabase_password_login(user.email, password)
    if not _matches_auth(user, auth_data):
        return _login_error()
    session.clear()
    if temporary_eligible(user):
        # No full-access identity or Supabase credentials are put in the cookie.
        session['setup_user_id'] = str(user.id)
        session['setup_version'] = user.session_version
        session['setup_started'] = int(now().timestamp())
        session.permanent = True
        return redirect(url_for('auth.change_password'))
    if not active_eligible(user):
        return _login_error()
    _start_session(user)
    return redirect(url_for('main.dashboard'))


def _login_error():
    flash('Invalid credentials, expired temporary password, or inactive account. Contact an administrator if needed.', 'danger')
    return redirect(url_for('auth.login'))


def _matches_auth(user, data):
    return bool(data and isinstance(data, dict) and
                str((data.get('user') or {}).get('id')) == str(user.auth_user_id))


def _start_session(user):
    session.clear()
    session['user_id'] = str(user.id)
    session['auth_user_id'] = str(user.auth_user_id)
    session['session_version'] = user.session_version
    session['last_seen'] = int(now().timestamp())
    session.permanent = True


def _setup_user(lock=False):
    try:
        uid = UUID(session.get('setup_user_id', ''))
        age = int(now().timestamp()) - session['setup_started']
        if age < 0 or age >= current_app.config['SESSION_TIMEOUT_MINUTES'] * 60:
            return None
    except (ValueError, TypeError, KeyError, AttributeError):
        return None
    query = select(AppUser).where(AppUser.id == uid)
    if lock:
        query = query.with_for_update()
    user = db.session.execute(query).scalar_one_or_none()
    if not temporary_eligible(user) or session.get('setup_version') != user.session_version:
        return None
    return user


def _setup_expired():
    session.clear()
    flash('Password setup expired. Sign in again or request a new temporary password.', 'warning')
    return redirect(url_for('auth.login'))


@auth_bp.get('/change-password')
def change_password():
    if not _setup_user():
        return _setup_expired()
    return render_template('change_password.html')


@auth_bp.post('/change-password')
def change_password_submit():
    csrf_check()
    user = _setup_user(lock=True)
    if not user:
        return _setup_expired()
    temporary = request.form.get('temporary_password', '')
    password = request.form.get('password', '')
    confirmation = request.form.get('confirm_password', '')
    if not password_valid(password, confirmation) or password == temporary or not temporary or len(temporary) > 1024:
        flash('Enter the current temporary password and a different matching new password (12–72 UTF-8 bytes).', 'danger')
        return redirect(url_for('auth.change_password'))
    # Re-authenticate; no bearer token or password is retained between requests.
    data = _supabase_password_login(user.email, temporary)
    if not _matches_auth(user, data) or not data.get('access_token'):
        flash('Incorrect temporary password. Try again.', 'danger')
        return redirect(url_for('auth.change_password'))
    if not temporary_eligible(user):
        return _setup_expired()
    try:
        set_password(data['access_token'], password)
        activate(user)
        audit(user, user.id, 'PASSWORD_SETUP_COMPLETED', TEMPORARY)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.warning('Temporary password setup failed for application user %s', user.id)
        session.clear()
        flash('Password setup could not be completed. Contact an administrator for another temporary password.', 'danger')
        return redirect(url_for('auth.login'))
    _start_session(user)
    flash('Password changed successfully. Your account is active.', 'success')
    return redirect(url_for('main.dashboard'))


@auth_bp.post('/cancel-password-setup')
def cancel_password_setup():
    csrf_check()
    session.clear()
    return redirect(url_for('auth.login'))


@auth_bp.post('/logout')
@login_required
def logout():
    csrf_check()
    session.clear()
    return redirect(url_for('auth.login'))


@auth_bp.get('/accept-invite')
def accept_invite():
    response = current_app.make_response(render_template('accept_invite.html'))
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


def _fresh_email_auth(token, user):
    """Called only after Supabase has authenticated this same bearer token.
    Require a fresh OTP/invitation/recovery authentication, not a password session
    or a refreshed session whose original email authentication predates this request.
    """
    try:
        payload = token.split('.')[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
        since = int(utc(user.activation_requested_at).timestamp()) if user.activation_requested_at else 0
        return (str(claims.get('sub')) == str(user.auth_user_id) and
                any(item.get('method') in ('otp', 'invite', 'recovery', 'magiclink')
                    and int(item.get('timestamp', 0)) >= since
                    for item in claims.get('amr', [])))
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, binascii.Error):
        return False


@auth_bp.post('/accept-invite')
def accept_invite_submit():
    csrf_check()
    access_token = request.form.get('access_token', '')
    password = request.form.get('password', '')
    if not access_token or len(access_token) > 8192 or not password_valid(password, request.form.get('confirm_password', '')):
        flash('Invitation link or passwords are invalid. Reopen the email link and try again.', 'danger')
        return redirect(url_for('auth.accept_invite'))
    try:
        remote_user = auth_user_from_token(access_token)
        auth_id = UUID(str(remote_user['id']))
        user = db.session.execute(select(AppUser).where(AppUser.auth_user_id == auth_id).with_for_update()).scalar_one_or_none()
        if (not user or user.activation_status != 'PENDING_ACTIVATION' or user.is_active
                or user.activation_method != EMAIL or not user.must_change_password
                or user.email.lower() != str(remote_user.get('email', '')).lower()
                or not _fresh_email_auth(access_token, user)):
            flash('This link is not linked to a current pending email activation. Contact your administrator.', 'danger')
            return redirect(url_for('auth.login'))
        set_password(access_token, password)
        activate(user)
        audit(user, user.id, 'PASSWORD_SETUP_COMPLETED', EMAIL)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.warning('Email password setup failed')
        flash('Password setup or account activation could not be completed. Contact an administrator.', 'danger')
        return redirect(url_for('auth.login'))
    session.clear()
    flash('Password created. Sign in with your username or email.', 'success')
    return redirect(url_for('auth.login'))
