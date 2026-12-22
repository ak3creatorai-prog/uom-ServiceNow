"""Collect proposed schedule revisions and protect duplicate Change creation."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0005_change_assessment'
down_revision = '0004_change_request_foundation'
branch_labels = None
depends_on = None


def user_fk(name, nullable=False):
    return sa.Column(name, sa.Uuid(), sa.ForeignKey('ims.app_users.id', ondelete='RESTRICT'), nullable=nullable)


def upgrade():
    op.create_table('change_schedule_revisions',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('ticket_id', sa.Uuid(), sa.ForeignKey('ims.change_details.ticket_id', ondelete='RESTRICT'), nullable=False),
        sa.Column('revision_number', sa.Integer(), nullable=False),
        sa.Column('planned_start_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('planned_end_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('schedule_status', sa.String(20), nullable=False),
        sa.Column('revision_reason', sa.Text()), user_fk('created_by'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        user_fk('confirmed_by', True), sa.Column('confirmed_at', sa.DateTime(timezone=True)),
        sa.Column('superseded_at', sa.DateTime(timezone=True)),
        sa.UniqueConstraint('ticket_id','revision_number',name='uq_change_schedule_revision'),
        sa.UniqueConstraint('id','ticket_id',name='uq_change_schedule_id_ticket'),
        sa.CheckConstraint("revision_number > 0 AND planned_end_at > planned_start_at",name='ck_change_schedule_window'),
        sa.CheckConstraint("schedule_status IN ('PROPOSED','CONFIRMED','SUPERSEDED','RELEASED')",name='ck_change_schedule_status'),
        schema='ims')
    op.create_index('uq_change_schedule_current','change_schedule_revisions',['ticket_id'],unique=True,
                    postgresql_where=sa.text("schedule_status IN ('PROPOSED','CONFIRMED')"),schema='ims')
    op.add_column('change_details',sa.Column('current_schedule_revision_id',sa.Uuid()),schema='ims')
    op.create_foreign_key('fk_change_current_schedule','change_details','change_schedule_revisions',
                          ['current_schedule_revision_id','ticket_id'],['id','ticket_id'],
                          source_schema='ims',referent_schema='ims',ondelete='RESTRICT')
    op.create_table('change_action_requests',
        sa.Column('id',sa.Uuid(),primary_key=True),user_fk('actor_id'),
        sa.Column('ticket_id',sa.Uuid(),sa.ForeignKey('ims.change_details.ticket_id',ondelete='RESTRICT')),
        sa.Column('action_name',sa.String(60),nullable=False),sa.Column('idempotency_key',sa.String(100),nullable=False),
        sa.Column('request_hash',sa.String(64),nullable=False),sa.Column('result_ticket_version',sa.Integer()),
        sa.Column('response_status',sa.Integer()),sa.Column('response_payload',postgresql.JSONB()),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('expires_at',sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint('actor_id','action_name','idempotency_key',name='uq_change_action_request'),schema='ims')
    for table in ('change_schedule_revisions','change_action_requests'):
        op.execute(f'REVOKE ALL ON ims.{table} FROM PUBLIC')
        for role in ('anon','authenticated'):
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN REVOKE ALL ON ims.{table} FROM {role}; END IF; END $$")


def downgrade():
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT 1 FROM ims.change_schedule_revisions)
       OR EXISTS (SELECT 1 FROM ims.change_action_requests)
       OR EXISTS (SELECT 1 FROM ims.change_details)
       THEN RAISE EXCEPTION 'Change assessment data exists; use a forward migration'; END IF; END $$""")
    op.drop_table('change_action_requests',schema='ims')
    op.drop_constraint('fk_change_current_schedule','change_details',schema='ims',type_='foreignkey')
    op.drop_column('change_details','current_schedule_revision_id',schema='ims')
    op.drop_table('change_schedule_revisions',schema='ims')
