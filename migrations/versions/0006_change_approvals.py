"""Sequential Change approval cycles and immutable decisions."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision='0006_change_approvals'
down_revision='0005_change_assessment'
branch_labels=None
depends_on=None

def user(name,nullable=False):
    return sa.Column(name,sa.Uuid(),sa.ForeignKey('ims.app_users.id',ondelete='RESTRICT'),nullable=nullable)

def upgrade():
    op.create_table('change_approval_cycles',
        sa.Column('id',sa.Uuid(),primary_key=True),
        sa.Column('ticket_id',sa.Uuid(),sa.ForeignKey('ims.change_details.ticket_id',ondelete='RESTRICT'),nullable=False),
        sa.Column('cycle_number',sa.Integer(),nullable=False),sa.Column('state',sa.String(24),nullable=False),
        user('submitted_by'),sa.Column('submitted_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('submitted_snapshot',postgresql.JSONB(),nullable=False),
        sa.Column('approved_at',sa.DateTime(timezone=True)),sa.Column('ended_at',sa.DateTime(timezone=True)),
        user('ended_by',True),sa.Column('end_reason',sa.Text()),
        sa.UniqueConstraint('ticket_id','cycle_number',name='uq_change_approval_cycle'),
        sa.CheckConstraint('cycle_number > 0',name='ck_change_approval_cycle_number'),
        sa.CheckConstraint("state IN ('PENDING_TECHNICAL','PENDING_BUSINESS','APPROVED','REJECTED','WITHDRAWN','REVOKED','CANCELLED','INVALIDATED')",name='ck_change_approval_cycle_state'),schema='ims')
    op.create_index('uq_change_approval_current','change_approval_cycles',['ticket_id'],unique=True,
        postgresql_where=sa.text("state IN ('PENDING_TECHNICAL','PENDING_BUSINESS','APPROVED')"),schema='ims')
    op.create_table('change_approval_decisions',
        sa.Column('id',sa.Uuid(),primary_key=True),
        sa.Column('cycle_id',sa.Uuid(),sa.ForeignKey('ims.change_approval_cycles.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('stage',sa.String(12),nullable=False),sa.Column('decision',sa.String(12),nullable=False),
        user('approver_id'),sa.Column('approver_name',sa.String(150),nullable=False),
        sa.Column('comments',sa.Text(),nullable=False),sa.Column('decided_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('snapshot',postgresql.JSONB(),nullable=False),
        sa.UniqueConstraint('cycle_id','stage',name='uq_change_approval_stage'),
        sa.UniqueConstraint('cycle_id','approver_id',name='uq_change_approval_independent'),
        sa.CheckConstraint("stage IN ('TECHNICAL','BUSINESS')",name='ck_change_approval_stage'),
        sa.CheckConstraint("decision IN ('APPROVED','REJECTED')",name='ck_change_approval_decision'),
        sa.CheckConstraint("length(trim(comments)) > 0 AND length(comments) <= 10000",name='ck_change_approval_comment'),schema='ims')
    for table in ('change_approval_cycles','change_approval_decisions'):
        op.execute(f'REVOKE ALL ON ims.{table} FROM PUBLIC')
        for role in ('anon','authenticated'):
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN REVOKE ALL ON ims.{table} FROM {role}; END IF; END $$")

def downgrade():
    op.execute("DO $$ BEGIN IF EXISTS (SELECT 1 FROM ims.change_approval_cycles) THEN RAISE EXCEPTION 'Change approval history exists; use a forward migration'; END IF; END $$")
    op.drop_table('change_approval_decisions',schema='ims')
    op.drop_table('change_approval_cycles',schema='ims')
