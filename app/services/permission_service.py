"""Approval permission administration. Callers commit or roll back the unit of work."""
from sqlalchemy import select
from ..extensions import db
from ..account_security import active_eligible
from ..models.identity import AppUser
from ..models.permissions import CHANGE_PERMISSIONS, UserPermission, UserPermissionHistory


def permission_codes(user_id):
    return set(db.session.scalars(select(UserPermission.permission_code).where(UserPermission.user_id == user_id)))


def effective_permissions(user):
    if not active_eligible(user) or user.role not in ('ADMIN','AGENT'):
        return set()
    return permission_codes(user.id)


def set_permissions(user_id, requested, actor_id):
    if not isinstance(requested, (list, tuple, set)) or any(
            not isinstance(p, str) or p not in CHANGE_PERMISSIONS for p in requested):
        raise ValueError('Invalid approval permission.')
    desired = set(requested)
    user = db.session.scalar(select(AppUser).where(AppUser.id == user_id).with_for_update())
    if user is None or user.activation_status == 'DELETED':
        raise LookupError('User not found.')
    if desired and user.role not in ('ADMIN','AGENT'):
        raise ValueError('Only Admin and Agent users may hold approval permissions.')
    current = {p.permission_code: p for p in db.session.scalars(select(UserPermission).where(UserPermission.user_id == user.id))}
    for code in sorted(desired - current.keys()):
        db.session.add(UserPermission(user_id=user.id, permission_code=code, granted_by=actor_id))
        db.session.add(UserPermissionHistory(user_id=user.id, permission_code=code, action='GRANTED', actor_id=actor_id))
    for code in sorted(current.keys() - desired):
        db.session.delete(current[code])
        db.session.add(UserPermissionHistory(user_id=user.id, permission_code=code, action='REVOKED', actor_id=actor_id))
    return desired
