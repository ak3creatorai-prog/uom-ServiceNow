from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from app.extensions import db
from .base import SCHEMA, uid, utcnow

class AppUser(db.Model):
    __tablename__ = "app_users"
    __table_args__ = (CheckConstraint("role IN ('ADMIN','AGENT','VIEWER')", name="ck_user_role"),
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
