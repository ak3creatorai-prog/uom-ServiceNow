from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from app.extensions import db
from .base import SCHEMA, uid

class TicketCategory(db.Model):
    __tablename__ = "ticket_categories"
    __table_args__ = (CheckConstraint("ticket_type IN ('INCIDENT','SERVICE_REQUEST','CHANGE_REQUEST')", name="ck_category_type"),
        UniqueConstraint("ticket_type", "id", name="uq_category_type_id"),
        Index("uq_category_name_ci", "ticket_type", func.lower(db.column('name')), unique=True),
        {"schema": SCHEMA})
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    ticket_type = db.Column(db.String(20), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

class TicketSubcategory(db.Model):
    __tablename__ = "ticket_subcategories"
    __table_args__ = (UniqueConstraint("category_id", "id", name="uq_subcategory_category_id"),
        Index("uq_subcategory_name_ci", "category_id", func.lower(db.column('name')), unique=True),
        {"schema": SCHEMA})
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    category_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.ticket_categories.id", ondelete="RESTRICT"), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

class TicketNumberCounter(db.Model):
    __tablename__ = "ticket_number_counters"
    __table_args__ = (CheckConstraint("ticket_type IN ('INCIDENT','SERVICE_REQUEST','CHANGE_REQUEST')", name="ck_counter_type"),
        CheckConstraint("last_number >= 0", name="ck_counter_nonnegative"), {"schema": SCHEMA})
    ticket_type = db.Column(db.String(20), primary_key=True)
    last_number = db.Column(db.Integer, nullable=False, default=0)
