"""Implementation baseline, immutable handovers, clarifications and related tickets."""
from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID, JSONB
from app.extensions import db
from .base import SCHEMA, uid, utcnow

OUTCOMES=('SUCCESSFUL','SUCCESSFUL_WITH_ISSUES','FAILED','ROLLED_BACK','NOT_IMPLEMENTED')
RELATIONSHIPS=('RELATED_TO','CAUSED_BY','RESOLVES','DEPENDS_ON','FOLLOW_UP_CHANGE')
def fk(table,column='id'):
    return ForeignKey(f'{SCHEMA}.{table}.{column}',ondelete='RESTRICT')

class ChangeExecution(db.Model):
    __tablename__='change_executions'
    __table_args__=(
        ForeignKeyConstraint(['schedule_revision_id','ticket_id'],[f'{SCHEMA}.change_schedule_revisions.id',f'{SCHEMA}.change_schedule_revisions.ticket_id'],name='fk_execution_schedule',ondelete='RESTRICT'),
        CheckConstraint("outcome IN ('SUCCESSFUL','SUCCESSFUL_WITH_ISSUES','FAILED','ROLLED_BACK','NOT_IMPLEMENTED')",name='ck_execution_outcome'),
        CheckConstraint("rollback_result IN ('SUCCESSFUL','FAILED','NOT_POSSIBLE')",name='ck_execution_rollback_result'),
        CheckConstraint("actual_downtime_minutes >= 0",name='ck_execution_downtime'),
        CheckConstraint("actual_end_at >= actual_start_at AND rollback_end_at >= rollback_start_at",name='ck_execution_time'),
        CheckConstraint("rollback_end_at IS NULL OR (rollback_start_at IS NOT NULL AND rollback_result IS NOT NULL AND rollback_summary IS NOT NULL)",name='ck_execution_rollback_complete'),
        CheckConstraint("outcome IS NULL OR (actual_end_at IS NOT NULL AND completion_team_id IS NOT NULL AND completed_by IS NOT NULL AND completion_summary IS NOT NULL AND validation_summary IS NOT NULL AND actual_downtime_minutes IS NOT NULL AND service_disruption IS NOT NULL AND plan_deviated IS NOT NULL AND follow_up_required IS NOT NULL)",name='ck_execution_complete'),
        CheckConstraint("reviewed_at IS NULL OR (reviewer_id IS NOT NULL AND outcome IS NOT NULL AND review_summary IS NOT NULL AND review_findings IS NOT NULL)",name='ck_execution_review_complete'),
        {'schema':SCHEMA})
    ticket_id=db.Column(UUID(as_uuid=True),fk('change_details','ticket_id'),primary_key=True)
    schedule_revision_id=db.Column(UUID(as_uuid=True))
    baseline=db.Column(db.JSON().with_variant(JSONB,'postgresql'),nullable=False)
    actual_start_at=db.Column(db.DateTime(timezone=True),nullable=False)
    started_by=db.Column(UUID(as_uuid=True),fk('app_users'),nullable=False)
    start_reason=db.Column(db.Text)
    actual_end_at=db.Column(db.DateTime(timezone=True))
    completion_team_id=db.Column(UUID(as_uuid=True),fk('teams'))
    completed_by=db.Column(UUID(as_uuid=True),fk('app_users'))
    outcome=db.Column(db.String(30))
    completion_summary=db.Column(db.Text)
    validation_summary=db.Column(db.Text)
    actual_downtime_minutes=db.Column(db.Integer)
    downtime_explanation=db.Column(db.Text)
    service_disruption=db.Column(db.Boolean)
    plan_deviated=db.Column(db.Boolean)
    deviation_explanation=db.Column(db.Text)
    follow_up_required=db.Column(db.Boolean)
    follow_up_details=db.Column(db.Text)
    lessons_learned=db.Column(db.Text)
    rollback_start_at=db.Column(db.DateTime(timezone=True))
    rollback_started_by=db.Column(UUID(as_uuid=True),fk('app_users'))
    rollback_reason=db.Column(db.Text)
    rollback_end_at=db.Column(db.DateTime(timezone=True))
    rollback_result=db.Column(db.String(20))
    rollback_summary=db.Column(db.Text)
    reviewer_id=db.Column(UUID(as_uuid=True),fk('app_users'))
    reviewed_at=db.Column(db.DateTime(timezone=True))
    review_summary=db.Column(db.Text)
    review_findings=db.Column(db.Text)
    review_recommendations=db.Column(db.Text)

class ChangeImplementer(db.Model):
    __tablename__='change_implementers'
    __table_args__=({'schema':SCHEMA},)
    id=db.Column(UUID(as_uuid=True),primary_key=True,default=uid)
    ticket_id=db.Column(UUID(as_uuid=True),fk('change_executions','ticket_id'),nullable=False)
    user_id=db.Column(UUID(as_uuid=True),fk('app_users'),nullable=False)
    assigned_by=db.Column(UUID(as_uuid=True),fk('app_users'),nullable=False)
    reason=db.Column(db.Text,nullable=False)
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=utcnow)

class ChangeClarification(db.Model):
    __tablename__='change_clarifications'
    __table_args__=(
        CheckConstraint("state IN ('AWAITING_RESPONSE','RESPONDED','RESOLVED')",name='ck_clarification_state'),
        {'schema':SCHEMA})
    id=db.Column(UUID(as_uuid=True),primary_key=True,default=uid)
    ticket_id=db.Column(UUID(as_uuid=True),fk('change_executions','ticket_id'),nullable=False)
    requested_by=db.Column(UUID(as_uuid=True),fk('app_users'),nullable=False)
    question=db.Column(db.Text,nullable=False)
    requested_at=db.Column(db.DateTime(timezone=True),nullable=False,default=utcnow)
    state=db.Column(db.String(20),nullable=False,default='AWAITING_RESPONSE')
    responded_by=db.Column(UUID(as_uuid=True),fk('app_users'))
    response=db.Column(db.Text)
    responded_at=db.Column(db.DateTime(timezone=True))
    resolved_by=db.Column(UUID(as_uuid=True),fk('app_users'))
    resolution=db.Column(db.Text)
    resolved_at=db.Column(db.DateTime(timezone=True))

class ChangeLink(db.Model):
    __tablename__='change_links'
    __table_args__=(
        UniqueConstraint('ticket_id','related_ticket_id','relationship',name='uq_change_related_ticket'),
        CheckConstraint("ticket_id <> related_ticket_id",name='ck_change_link_self'),
        CheckConstraint("relationship IN ('RELATED_TO','CAUSED_BY','RESOLVES','DEPENDS_ON','FOLLOW_UP_CHANGE')",name='ck_change_link_relationship'),
        {'schema':SCHEMA})
    id=db.Column(UUID(as_uuid=True),primary_key=True,default=uid)
    ticket_id=db.Column(UUID(as_uuid=True),fk('change_details','ticket_id'),nullable=False)
    related_ticket_id=db.Column(UUID(as_uuid=True),fk('tickets'),nullable=False)
    relationship=db.Column(db.String(20),nullable=False)
    created_by=db.Column(UUID(as_uuid=True),fk('app_users'),nullable=False)
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=utcnow)
