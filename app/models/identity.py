from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, UniqueConstraint, func, false
from sqlalchemy.dialects.postgresql import UUID
from app.extensions import db
from .base import SCHEMA, uid, utcnow

class AppUser(db.Model):
    __tablename__ = "app_users"
    __table_args__ = (CheckConstraint("role IN ('ADMIN','AGENT','VIEWER')", name="ck_user_role"),
        CheckConstraint("activation_status IN ('ACTIVE','INACTIVE','PENDING_ACTIVATION','DELETED')", name="ck_user_activation_status"),
        CheckConstraint("activation_method IS NULL OR activation_method IN ('TEMPORARY','EMAIL')", name="ck_user_activation_method"),
        Index("uq_app_users_username_ci", func.lower(db.column('username')), unique=True),
        Index("uq_app_users_email_ci", func.lower(db.column('email')), unique=True),
        {"schema": SCHEMA})
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    # Supabase auth.users is managed outside our migration; avoid cross-schema FK lifecycle coupling.
    auth_user_id = db.Column(UUID(as_uuid=True), unique=True, nullable=True)
    username = db.Column(db.String(80), nullable=False)
    email = db.Column(db.String(254), nullable=False)
    display_name = db.Column(db.String(150), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="VIEWER")
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    activation_status = db.Column(db.String(20), nullable=False, default="ACTIVE")
    activation_requested_at = db.Column(db.DateTime(timezone=True), nullable=True)
    activation_method = db.Column(db.String(20), nullable=True)
    must_change_password = db.Column(db.Boolean, nullable=False, default=False, server_default=false())
    temporary_password_expires_at = db.Column(db.DateTime(timezone=True), nullable=True)
    password_changed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    session_version = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

class Team(db.Model):
    __tablename__ = "teams"
    __table_args__ = (Index("uq_teams_name_ci", func.lower(db.column('name')), unique=True), {"schema": SCHEMA})
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text)
    is_active = db.Column(db.Boolean, nullable=False, default=True) 
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

class UserTeam(db.Model):
    __tablename__ = "user_teams"
    __table_args__ = {"schema": SCHEMA}
    user_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.app_users.id", ondelete="RESTRICT"), primary_key=True)
    team_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.teams.id", ondelete="RESTRICT"), primary_key=True)
    joined_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

class UserSecurityAudit(db.Model):
    __tablename__ = "user_security_audit"
    __table_args__ = (Index("ix_user_security_audit_user_time", "user_id", "created_at"), {"schema": SCHEMA})
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    user_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.app_users.id", ondelete="RESTRICT"), nullable=False)
    actor_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.app_users.id", ondelete="RESTRICT"), nullable=True)
    action = db.Column(db.String(60), nullable=False)
    method = db.Column(db.String(20), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
