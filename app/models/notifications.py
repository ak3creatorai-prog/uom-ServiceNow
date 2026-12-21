from sqlalchemy import ForeignKey, Index, CheckConstraint
from sqlalchemy.dialects.postgresql import UUID, JSONB
from app.extensions import db
from .base import SCHEMA, uid, utcnow

class Notification(db.Model):
    __tablename__ = "notifications"
    __table_args__ = {"schema": SCHEMA}
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    ticket_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.tickets.id", ondelete="RESTRICT"), nullable=False)
    event_type = db.Column(db.String(60), nullable=False)
    message = db.Column(db.Text, nullable=False)
    event_key = db.Column(db.String(200), unique=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

class NotificationRecipient(db.Model):
    __tablename__ = "notification_recipients"
    __table_args__ = {"schema": SCHEMA}
    notification_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.notifications.id", ondelete="RESTRICT"), primary_key=True)
    user_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.app_users.id", ondelete="RESTRICT"), primary_key=True)
    read_at = db.Column(db.DateTime(timezone=True))

class OutboxEvent(db.Model):
    __tablename__ = "outbox_events"
    __table_args__ = (CheckConstraint("attempt_count >= 0", name="ck_outbox_attempts"),
        Index("ix_outbox_unprocessed", "created_at", postgresql_where=db.text("processed_at IS NULL")), {"schema": SCHEMA})
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    event_type = db.Column(db.String(60), nullable=False)
    aggregate_id = db.Column(UUID(as_uuid=True), nullable=False)
    payload = db.Column(JSONB, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    processed_at = db.Column(db.DateTime(timezone=True))
    attempt_count = db.Column(db.Integer, nullable=False, default=0)

class ScheduledJobRun(db.Model):
    __tablename__ = "scheduled_job_runs"
    __table_args__ = {"schema": SCHEMA}
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    job_name = db.Column(db.String(100), nullable=False)
    started_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    finished_at = db.Column(db.DateTime(timezone=True))
    status = db.Column(db.String(30), nullable=False)
    error_summary = db.Column(db.Text)
