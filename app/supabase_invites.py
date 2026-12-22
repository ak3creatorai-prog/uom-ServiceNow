"""Supabase invitation API. Privileged key never sent to a browser."""
import json
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from flask import current_app

class SupabaseInviteError(Exception):
    pass

def _request(path, method, payload=None, bearer=None, admin=False):
    cfg = current_app.config
    key = cfg['SUPABASE_SECRET_KEY'] if admin else cfg['SUPABASE_ANON_KEY']
    if not cfg['SUPABASE_URL'] or not key:
        raise SupabaseInviteError('Supabase API configuration is incomplete.')
    headers = {'apikey': key, 'Content-Type': 'application/json'}
    if admin and not key.startswith('sb_secret_'):
        headers['Authorization'] = 'Bearer ' + key
    elif bearer:
        headers['Authorization'] = 'Bearer ' + bearer
    req = Request(cfg['SUPABASE_URL'] + '/auth/v1/' + path,
                  data=json.dumps(payload).encode() if payload is not None else None,
                  headers=headers, method=method)
    try:
        with urlopen(req, timeout=15) as response:
            raw = response.read()
            return json.loads(raw) if raw else {}
    except HTTPError as exc:
        # Do not log tokens, keys, or raw upstream response bodies.
        if exc.code in (400, 409, 422):
            raise SupabaseInviteError('Supabase rejected the request (possible duplicate email or invalid configuration).') from exc
        raise SupabaseInviteError(f'Supabase request failed (HTTP {exc.code}).') from exc
    except (URLError, TimeoutError, ValueError) as exc:
        raise SupabaseInviteError('Unable to reach Supabase authentication service.') from exc

def invite_user(email):
    return _request('invite', 'POST', {
        'email': email,
        'data': {'invited_from': 'uom-service-now'}
    }, admin=True)  # redirect_to is passed as query parameter below instead

def invite_user_with_redirect(email):
    from urllib.parse import urlencode
    redirect = current_app.config['PUBLIC_BASE_URL'] + '/accept-invite'
    return _request('invite?' + urlencode({'redirect_to': redirect}), 'POST', {'email': email}, admin=True)

def delete_auth_user(auth_id):
    return _request('admin/users/' + str(auth_id), 'DELETE', admin=True)

def auth_user_from_token(access_token):
    return _request('user', 'GET', bearer=access_token)

def set_password(access_token, password):
    return _request('user', 'PUT', {'password': password}, bearer=access_token)


def send_password_recovery(email):
    """Supabase sends recovery mail; never expose admin credentials to the browser."""
    from urllib.parse import urlencode
    redirect = current_app.config['PUBLIC_BASE_URL'] + '/accept-invite'
    return _request('recover?' + urlencode({'redirect_to': redirect}), 'POST', {'email': email})

def get_auth_user(auth_id):
    try:
        return _request('admin/users/' + str(auth_id), 'GET', admin=True)
    except SupabaseInviteError as exc:
        if getattr(exc.__cause__, 'code', None) == 404:
            return None
        raise


def create_auth_user(email, password):
    """Admin creates confirmed email/password identity without sending mail."""
    return _request('admin/users', 'POST', {
        'email': email, 'password': password, 'email_confirm': True
    }, admin=True)


def admin_set_password(auth_id, password, confirm_email=False):
    payload = {'password': password}
    if confirm_email:
        payload['email_confirm'] = True
    return _request('admin/users/' + str(auth_id), 'PUT', payload, admin=True)
