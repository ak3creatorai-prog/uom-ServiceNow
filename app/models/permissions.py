"""Application permissions independent of the user's base role."""
from sqlalchemy import CheckConstraint, ForeignKey, Index
from sqlalchemy.dialects.postgresql import UUID
from app.extensions import db
from .base import SCHEMA, uid, utcnow

CHANGE_PERMISSIONS = ('CHANGE_TECHNICAL_APPROVER', 'CHANGE_BUSINESS_APPROVER')
PERMISSION_CHECK = "permission_code IN ('CHANGE_TECHNICAL_APPROVER','CHANGE_BUSINESS_APPROVER')"


class UserPermission(db.Model):
    __tablename__ = 'user_permissions'
    __table_args__ = (CheckConstraint(PERMISSION_CHECK, name='ck_user_permission_code'), {'schema': SCHEMA})
    user_id = db.Column(UUID(as_uuid=True), ForeignKey(f'{SCHEMA}.app_users.id', ondelete='RESTRICT'), primary_key=True)
    permission_code = db.Column(db.String(40), primary_key=True)
    granted_by = db.Column(UUID(as_uuid=True), ForeignKey(f'{SCHEMA}.app_users.id', ondelete='RESTRICT'), nullable=False)
    granted_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)


class UserPermissionHistory(db.Model):
    __tablename__ = 'user_permission_history'
    __table_args__ = (
        CheckConstraint(PERMISSION_CHECK, name='ck_permission_history_code'),
        CheckConstraint("action IN ('GRANTED','REVOKED')", name='ck_permission_history_action'),
        Index('ix_permission_history_user_time', 'user_id', 'created_at'),
        {'schema': SCHEMA})
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    user_id = db.Column(UUID(as_uuid=True), ForeignKey(f'{SCHEMA}.app_users.id', ondelete='RESTRICT'), nullable=False)
    permission_code = db.Column(db.String(40), nullable=False)
    action = db.Column(db.String(20), nullable=False)
    actor_id = db.Column(UUID(as_uuid=True), ForeignKey(f'{SCHEMA}.app_users.id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
