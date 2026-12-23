from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from app.extensions import db
from .base import SCHEMA, uid, utcnow

class Ticket(db.Model):
    __tablename__ = "tickets"
    __table_args__ = (
        CheckConstraint("(ticket_type = 'INCIDENT' AND priority_code IN ('P1','P2','P3','P4') AND status IN ('NEW','ASSIGNED','IN_PROGRESS','PENDING_INFORMATION','ON_HOLD','RESOLVED','REVIEW','CLOSED','CANCELLED')) OR (ticket_type = 'SERVICE_REQUEST' AND priority_code IN ('HIGH','MEDIUM','LOW') AND status IN ('NEW','ASSIGNED','IN_PROGRESS','ON_HOLD','COMPLETED','CANCELLED')) OR (ticket_type = 'CHANGE_REQUEST' AND priority_code IN ('CRITICAL','HIGH','MEDIUM','LOW') AND status IN ('NEW','ASSESSMENT','PENDING_APPROVAL','APPROVED','SCHEDULED','IN_PROGRESS','ON_HOLD','ROLLED_BACK','REVIEW','CLOSED','CANCELLED'))", name="ck_ticket_type_priority_status"),
        CheckConstraint("length(btrim(title)) > 0 AND length(btrim(description)) > 0", name="ck_ticket_text"),
        CheckConstraint("version > 0", name="ck_ticket_version"),
        CheckConstraint("(ticket_type = 'INCIDENT' AND ticket_number ~ '^INC-?[0-9]{6,}$') OR (ticket_type = 'SERVICE_REQUEST' AND ticket_number ~ '^SR-?[0-9]{6,}$') OR (ticket_type = 'CHANGE_REQUEST' AND ticket_number ~ '^CHG-?[0-9]{6,}$')", name="ck_ticket_number_prefix"),
        CheckConstraint("(ticket_type <> 'CHANGE_REQUEST' AND (status NOT IN ('ASSIGNED','IN_PROGRESS','PENDING_INFORMATION','ON_HOLD','RESOLVED','REVIEW') OR assignee_id IS NOT NULL)) OR (ticket_type = 'CHANGE_REQUEST' AND (status NOT IN ('PENDING_APPROVAL','APPROVED','SCHEDULED','IN_PROGRESS','ROLLED_BACK','REVIEW','CLOSED') OR assignee_id IS NOT NULL))", name="ck_ticket_assignee_required"),
        CheckConstraint("status <> 'COMPLETED' OR (completion_summary IS NOT NULL AND length(btrim(completion_summary)) > 0 AND completed_at IS NOT NULL)", name="ck_sr_completed_summary"),
        CheckConstraint("ticket_type <> 'INCIDENT' OR status NOT IN ('RESOLVED','REVIEW','CLOSED') OR (resolution_summary IS NOT NULL AND length(btrim(resolution_summary)) > 0)", name="ck_incident_resolution_summary"),
        CheckConstraint("status <> 'CANCELLED' OR cancelled_at IS NOT NULL", name="ck_ticket_cancelled_at"),
        CheckConstraint("ticket_type <> 'SERVICE_REQUEST' OR (resolution_summary IS NULL AND resolved_at IS NULL AND closed_at IS NULL)", name="ck_sr_no_incident_fields"),
        CheckConstraint("ticket_type <> 'INCIDENT' OR (completion_summary IS NULL AND completed_at IS NULL)", name="ck_incident_no_sr_fields"),
        CheckConstraint("ticket_type <> 'CHANGE_REQUEST' OR (environment IS NULL AND resolution_summary IS NULL AND resolved_at IS NULL AND completion_summary IS NULL AND completed_at IS NULL)", name="ck_change_no_legacy_fields"),
        CheckConstraint("ticket_type <> 'CHANGE_REQUEST' OR (status <> 'CLOSED' OR closed_at IS NOT NULL)", name="ck_change_closed_at"),
        CheckConstraint("ticket_type <> 'CHANGE_REQUEST' OR length(description) <= 10000", name="ck_change_description_length"),
        ForeignKeyConstraint(["ticket_type", "category_id"], [f"{SCHEMA}.ticket_categories.ticket_type", f"{SCHEMA}.ticket_categories.id"], name="fk_ticket_category_type"),
        ForeignKeyConstraint(["category_id", "subcategory_id"], [f"{SCHEMA}.ticket_subcategories.category_id", f"{SCHEMA}.ticket_subcategories.id"], name="fk_ticket_subcategory_category"),
        UniqueConstraint("id", "ticket_type", name="uq_ticket_id_type"),
        Index("ix_ticket_type_status_created", "ticket_type", "status", "created_at"),
        Index("ix_ticket_team_status", "owning_team_id", "status"),
        Index("ix_ticket_assignee_status", "assignee_id", "status"),
        Index("ix_ticket_creator_created", "created_by", "created_at"),
        {"schema": SCHEMA},
    )
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    ticket_number = db.Column(db.String(20), nullable=False, unique=True)
    ticket_type = db.Column(db.String(20), nullable=False)
    title = db.Column(db.String(250), nullable=False)
    description = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(30), nullable=False)
    priority_code = db.Column(db.String(20), nullable=False)
    category_id = db.Column(UUID(as_uuid=True), nullable=False)
    subcategory_id = db.Column(UUID(as_uuid=True))
    environment = db.Column(db.String(100))
    owning_team_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.teams.id", ondelete="RESTRICT"), nullable=False)
    assignee_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.app_users.id", ondelete="RESTRICT"))
    created_by = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.app_users.id", ondelete="RESTRICT"), nullable=False)
    resolution_summary = db.Column(db.Text)
    completion_summary = db.Column(db.Text)
    resolved_at = db.Column(db.DateTime(timezone=True))
    closed_at = db.Column(db.DateTime(timezone=True))
    completed_at = db.Column(db.DateTime(timezone=True))
    cancelled_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    version = db.Column(db.Integer, nullable=False, default=1)
