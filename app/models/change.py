"""CR-Phase 1 master data and draft assessment foundation."""
from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import declared_attr
from app.extensions import db
from .base import SCHEMA, uid, utcnow


class _ChangeMaster:
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    name = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_by = db.Column(UUID(as_uuid=True), ForeignKey(f'{SCHEMA}.app_users.id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    updated_by = db.Column(UUID(as_uuid=True), ForeignKey(f'{SCHEMA}.app_users.id', ondelete='RESTRICT'), nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    @declared_attr.directive
    def __table_args__(cls):
        return (Index('uq_' + cls.__tablename__ + '_name_ci', func.lower(db.column('name')), unique=True),
                CheckConstraint("length(trim(name)) > 0", name='ck_' + cls.__tablename__ + '_name'),
                {'schema': SCHEMA})


class ChangeEnvironment(_ChangeMaster, db.Model):
    __tablename__ = 'change_environments'


class ChangeService(_ChangeMaster, db.Model):
    __tablename__ = 'change_services'


ASSESSMENT_TEXT_FIELDS = ('business_justification', 'implementation_plan', 'test_plan',
                          'rollback_plan', 'rollback_criteria', 'risk_mitigation_plan',
                          'communication_plan', 'assessment_notes')


class ChangeDetail(db.Model):
    __tablename__ = 'change_details'
    __table_args__ = (
        ForeignKeyConstraint(['ticket_id', 'ticket_type'], [f'{SCHEMA}.tickets.id', f'{SCHEMA}.tickets.ticket_type'],
                             name='fk_change_ticket_type', ondelete='RESTRICT'),
        ForeignKeyConstraint(['current_schedule_revision_id','ticket_id'], [f'{SCHEMA}.change_schedule_revisions.id', f'{SCHEMA}.change_schedule_revisions.ticket_id'],
                             name='fk_change_current_schedule', use_alter=True, ondelete='RESTRICT'),
        CheckConstraint("ticket_type = 'CHANGE_REQUEST'", name='ck_change_ticket_type'),
        CheckConstraint("hold_previous_status IN ('ASSESSMENT','APPROVED','SCHEDULED')", name='ck_change_hold_previous'),
        CheckConstraint("change_type IN ('NORMAL','EMERGENCY')", name='ck_change_type'),
        CheckConstraint("technical_risk IN ('LOW','MEDIUM','HIGH')", name='ck_change_technical_risk'),
        CheckConstraint("business_impact IN ('LOW','MEDIUM','HIGH')", name='ck_change_business_impact'),
        CheckConstraint("overall_risk IN ('LOW','MEDIUM','HIGH','CRITICAL')", name='ck_change_overall_risk'),
        CheckConstraint("implementation_complexity IN ('LOW','MEDIUM','HIGH')", name='ck_change_complexity'),
        CheckConstraint("expected_downtime_minutes >= 0", name='ck_change_downtime'),
        CheckConstraint(" AND ".join(f"({field} IS NULL OR length({field}) <= 10000)" for field in ASSESSMENT_TEXT_FIELDS),
                        name='ck_change_assessment_lengths'),
        Index('ix_change_type_risk', 'change_type', 'overall_risk'),
        {'schema': SCHEMA})
    ticket_id = db.Column(UUID(as_uuid=True), primary_key=True)
    ticket_type = db.Column(db.String(20), nullable=False, default='CHANGE_REQUEST')
    change_type = db.Column(db.String(20), nullable=False, default='NORMAL')
    environment_id = db.Column(UUID(as_uuid=True), ForeignKey(f'{SCHEMA}.change_environments.id', ondelete='RESTRICT'), nullable=False)
    business_justification = db.Column(db.Text)
    technical_risk = db.Column(db.String(10))
    business_impact = db.Column(db.String(10))
    overall_risk = db.Column(db.String(10))
    implementation_complexity = db.Column(db.String(10))
    implementation_plan = db.Column(db.Text)
    test_plan = db.Column(db.Text)
    rollback_plan = db.Column(db.Text)
    rollback_criteria = db.Column(db.Text)
    risk_mitigation_plan = db.Column(db.Text)
    communication_plan = db.Column(db.Text)
    expected_downtime_minutes = db.Column(db.Integer)
    assessment_notes = db.Column(db.Text)
    hold_previous_status = db.Column(db.String(30))
    hold_reason = db.Column(db.Text)
    current_schedule_revision_id = db.Column(UUID(as_uuid=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class ChangeAffectedService(db.Model):
    __tablename__ = 'change_affected_services'
    __table_args__ = (Index('ix_change_affected_service', 'service_id'), {'schema': SCHEMA})
    ticket_id = db.Column(UUID(as_uuid=True), ForeignKey(f'{SCHEMA}.change_details.ticket_id', ondelete='RESTRICT'), primary_key=True)
    service_id = db.Column(UUID(as_uuid=True), ForeignKey(f'{SCHEMA}.change_services.id', ondelete='RESTRICT'), primary_key=True)
    added_by = db.Column(UUID(as_uuid=True), ForeignKey(f'{SCHEMA}.app_users.id', ondelete='RESTRICT'), nullable=False)
    added_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
