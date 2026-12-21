"""Server-side Supabase password authentication and local session controls.

Never store Supabase access/refresh tokens in Flask's client-side cookie.
"""
import json
import secrets
from datetime import datetime, timezone
from functools import wraps
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID
from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for, abort
from sqlalchemy import func, or_
from .extensions import db
from .models.identity import AppUser
from .supabase_invites import auth_user_from_token, set_password, SupabaseInviteError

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
            return redirect(url_for('auth.login'))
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
    if not user or not user.is_active or str(user.auth_user_id) != session.get('auth_user_id'):
        session.clear()
        return
    g.current_user = user
    session['last_seen'] = now

@auth_bp.get('/login')
def login():
    if g.current_user:
        return redirect(url_for('main.dashboard'))
    return render_template('login.html')

@auth_bp.post('/login')
def login_submit():
    csrf_check()
    identifier = request.form.get('identifier', '').strip()
    password = request.form.get('password', '')
    if not identifier or not password:
        flash('Enter your username/email and password.', 'danger')
        return redirect(url_for('auth.login'))
    user = db.session.query(AppUser).filter(
        or_(func.lower(AppUser.username) == identifier.lower(),
            func.lower(AppUser.email) == identifier.lower())).first()
    if not user or not user.is_active or not user.auth_user_id:
        flash('Invalid credentials or inactive account.', 'danger')
        return redirect(url_for('auth.login'))
    auth_data = _supabase_password_login(user.email, password)
    if not auth_data or str(auth_data.get('user', {}).get('id')) != str(user.auth_user_id):
        flash('Invalid credentials or authentication unavailable.', 'danger')
        return redirect(url_for('auth.login'))
    session.clear()
    session['user_id'] = str(user.id)
    session['auth_user_id'] = str(user.auth_user_id)
    session['last_seen'] = int(datetime.now(timezone.utc).timestamp())
    session.permanent = True
    return redirect(url_for('main.dashboard'))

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


@auth_bp.post('/accept-invite')
def accept_invite_submit():
    csrf_check()
    access_token = request.form.get('access_token', '')
    password = request.form.get('password', '')
    if not access_token or len(access_token) > 8192 or not 12 <= len(password) <= 128:
        flash('Invitation link is invalid or password does not meet requirements.', 'danger')
        return redirect(url_for('auth.accept_invite'))
    try:
        remote_user = auth_user_from_token(access_token)
        auth_id = UUID(str(remote_user['id']))
        user = db.session.query(AppUser).filter_by(auth_user_id=auth_id).first()
        if not user or user.activation_status != 'PENDING_ACTIVATION' or user.is_active or user.email.lower() != str(remote_user.get('email', '')).lower():
            flash('This invitation is not linked to a pending application user.', 'danger')
            return redirect(url_for('auth.login'))
        set_password(access_token, password)
        # Only mark active after Supabase confirms password update.
        user.activation_status = 'ACTIVE'
        user.is_active = True
        user.activation_requested_at = None
        db.session.commit()
    except (SupabaseInviteError, KeyError, ValueError, TypeError):
        db.session.rollback()
        flash('Password setup or account activation could not be completed. Contact an administrator.', 'danger')
        return redirect(url_for('auth.login'))
    flash('Password created. Sign in with your username or email.', 'success')
    return redirect(url_for('auth.login'))
