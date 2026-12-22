"""Implementation history and review foundation."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision='0008_change_execution'
down_revision='0007_change_scheduling'
branch_labels=None
depends_on=None

def ident(name,table,column='id',nullable=True,primary_key=False):
    return sa.Column(name,sa.Uuid(),sa.ForeignKey(f'ims.{table}.{column}',ondelete='RESTRICT'),nullable=nullable,primary_key=primary_key)

def dt(name,nullable=True):
    return sa.Column(name,sa.DateTime(timezone=True),nullable=nullable)

def upgrade():
    op.create_table('change_executions',
        ident('ticket_id','change_details','ticket_id',False,True),
        sa.Column('schedule_revision_id',sa.Uuid()),
        sa.Column('baseline',postgresql.JSONB(),nullable=False),
        dt('actual_start_at',False),ident('started_by','app_users',nullable=False),
        sa.Column('start_reason',sa.Text()),dt('actual_end_at'),
        ident('completion_team_id','teams'),ident('completed_by','app_users'),
        sa.Column('outcome',sa.String(30)),
        *[sa.Column(n,sa.Text()) for n in ('completion_summary','validation_summary','downtime_explanation','deviation_explanation','follow_up_details','lessons_learned','rollback_reason','rollback_summary','review_summary','review_findings','review_recommendations')],
        sa.Column('actual_downtime_minutes',sa.Integer()),
        *[sa.Column(n,sa.Boolean()) for n in ('service_disruption','plan_deviated','follow_up_required')],
        dt('rollback_start_at'),ident('rollback_started_by','app_users'),dt('rollback_end_at'),sa.Column('rollback_result',sa.String(20)),
        ident('reviewer_id','app_users'),dt('reviewed_at'),
        sa.ForeignKeyConstraint(['schedule_revision_id','ticket_id'],['ims.change_schedule_revisions.id','ims.change_schedule_revisions.ticket_id'],name='fk_execution_schedule',ondelete='RESTRICT'),
        sa.CheckConstraint("outcome IN ('SUCCESSFUL','SUCCESSFUL_WITH_ISSUES','FAILED','ROLLED_BACK','NOT_IMPLEMENTED')",name='ck_execution_outcome'),
        sa.CheckConstraint("rollback_result IN ('SUCCESSFUL','FAILED','NOT_POSSIBLE')",name='ck_execution_rollback_result'),
        sa.CheckConstraint("actual_downtime_minutes >= 0",name='ck_execution_downtime'),
        sa.CheckConstraint("actual_end_at >= actual_start_at AND rollback_end_at >= rollback_start_at",name='ck_execution_time'),
        sa.CheckConstraint("rollback_end_at IS NULL OR (rollback_start_at IS NOT NULL AND rollback_result IS NOT NULL AND rollback_summary IS NOT NULL)",name='ck_execution_rollback_complete'),
        sa.CheckConstraint("outcome IS NULL OR (actual_end_at IS NOT NULL AND completion_team_id IS NOT NULL AND completed_by IS NOT NULL AND completion_summary IS NOT NULL AND validation_summary IS NOT NULL AND actual_downtime_minutes IS NOT NULL AND service_disruption IS NOT NULL AND plan_deviated IS NOT NULL AND follow_up_required IS NOT NULL)",name='ck_execution_complete'),
        sa.CheckConstraint("reviewed_at IS NULL OR (reviewer_id IS NOT NULL AND outcome IS NOT NULL AND review_summary IS NOT NULL AND review_findings IS NOT NULL)",name='ck_execution_review_complete'),schema='ims')
    op.create_table('change_implementers',sa.Column('id',sa.Uuid(),primary_key=True),
        ident('ticket_id','change_executions','ticket_id',False),ident('user_id','app_users',nullable=False),
        ident('assigned_by','app_users',nullable=False),sa.Column('reason',sa.Text(),nullable=False),dt('created_at',False),schema='ims')
    op.create_table('change_clarifications',sa.Column('id',sa.Uuid(),primary_key=True),
        ident('ticket_id','change_executions','ticket_id',False),ident('requested_by','app_users',nullable=False),
        sa.Column('question',sa.Text(),nullable=False),dt('requested_at',False),sa.Column('state',sa.String(20),nullable=False),
        ident('responded_by','app_users'),sa.Column('response',sa.Text()),dt('responded_at'),ident('resolved_by','app_users'),
        sa.Column('resolution',sa.Text()),dt('resolved_at'),
        sa.CheckConstraint("state IN ('AWAITING_RESPONSE','RESPONDED','RESOLVED')",name='ck_clarification_state'),schema='ims')
    op.create_table('change_links',sa.Column('id',sa.Uuid(),primary_key=True),
        ident('ticket_id','change_details','ticket_id',False),ident('related_ticket_id','tickets',nullable=False),
        sa.Column('relationship',sa.String(20),nullable=False),ident('created_by','app_users',nullable=False),dt('created_at',False),
        sa.UniqueConstraint('ticket_id','related_ticket_id','relationship',name='uq_change_related_ticket'),
        sa.CheckConstraint("ticket_id <> related_ticket_id",name='ck_change_link_self'),
        sa.CheckConstraint("relationship IN ('RELATED_TO','CAUSED_BY','RESOLVES','DEPENDS_ON','FOLLOW_UP_CHANGE')",name='ck_change_link_relationship'),schema='ims')
    for name in ('change_executions','change_implementers','change_clarifications','change_links'):
        op.execute(f'REVOKE ALL ON ims.{name} FROM PUBLIC')
        for role in ('anon','authenticated'):
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN REVOKE ALL ON ims.{name} FROM {role}; END IF; END $$")

def downgrade():
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT 1 FROM ims.change_executions) OR EXISTS (SELECT 1 FROM ims.change_links) THEN RAISE EXCEPTION 'Change execution or link history exists; use a forward migration'; END IF; END $$""")
    for name in ('change_links','change_clarifications','change_implementers','change_executions'):
        op.drop_table(name,schema='ims')
