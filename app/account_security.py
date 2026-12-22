"""Local account lifecycle and password provisioning helpers (never store secrets)."""
import secrets
from datetime import datetime, timedelta, timezone
from .extensions import db
from .models.identity import UserSecurityAudit

TEMPORARY = 'TEMPORARY'
EMAIL = 'EMAIL'
METHODS = (TEMPORARY, EMAIL)

def now():
    return datetime.now(timezone.utc)

def utc(value):
    # PostgreSQL returns aware timestamps; SQLite test fixtures may not.
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value

def temporary_password():
    return secrets.token_urlsafe(24) + 'Aa1!'

def temporary_eligible(user):
    return bool(user and user.auth_user_id and not user.is_active
                and user.activation_status == 'PENDING_ACTIVATION'
                and user.activation_method == TEMPORARY and user.must_change_password
                and user.temporary_password_expires_at
                and utc(user.temporary_password_expires_at) > now())

def active_eligible(user):
    return bool(user and user.auth_user_id and user.is_active
                and user.activation_status == 'ACTIVE' and not user.must_change_password)

def revoke(user):
    user.session_version = (user.session_version or 0) + 1
    user.is_active = False
    user.activation_status = 'INACTIVE'
    user.activation_method = None
    user.activation_requested_at = None
    user.temporary_password_expires_at = None
    user.must_change_password = False

def pending(user, method, requested_at=None):
    user.is_active = False
    user.activation_status = 'PENDING_ACTIVATION'
    user.activation_method = method
    user.must_change_password = True
    user.activation_requested_at = requested_at or now()
    user.temporary_password_expires_at = now() + timedelta(hours=24) if method == TEMPORARY else None

def activate(user):
    user.is_active = True
    user.activation_status = 'ACTIVE'
    user.must_change_password = False
    user.activation_method = None
    user.activation_requested_at = None
    user.temporary_password_expires_at = None
    user.password_changed_at = now()
    user.session_version = (user.session_version or 0) + 1

def audit(user, actor_id, action, method=None):
    db.session.add(UserSecurityAudit(user_id=user.id, actor_id=actor_id,
                                    action=action, method=method))

def password_valid(password, confirmation):
    return (12 <= len(password) <= 128 and len(password.encode('utf-8')) <= 72
            and password == confirmation)
