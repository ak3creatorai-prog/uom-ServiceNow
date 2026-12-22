"""Change scheduling reservations, hold provenance and conflict acknowledgements."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision='0007_change_scheduling'
down_revision='0006_change_approvals'
branch_labels=None
depends_on=None

def upgrade():
    op.add_column('change_details',sa.Column('hold_previous_status',sa.String(30)),schema='ims')
    op.add_column('change_details',sa.Column('hold_reason',sa.Text()),schema='ims')
    op.create_check_constraint('ck_change_hold_previous','change_details',"hold_previous_status IN ('ASSESSMENT','APPROVED','SCHEDULED')",schema='ims')
    op.create_table('change_schedule_acknowledgements',
        sa.Column('id',sa.Uuid(),primary_key=True),
        sa.Column('ticket_id',sa.Uuid(),sa.ForeignKey('ims.change_details.ticket_id',ondelete='RESTRICT'),nullable=False),
        sa.Column('actor_id',sa.Uuid(),sa.ForeignKey('ims.app_users.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('action_name',sa.String(40),nullable=False),
        sa.Column('ticket_version',sa.Integer(),nullable=False),
        sa.Column('conflicts',postgresql.JSONB(),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),schema='ims')
    op.execute('REVOKE ALL ON ims.change_schedule_acknowledgements FROM PUBLIC')
    for role in ('anon','authenticated'):
        op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN REVOKE ALL ON ims.change_schedule_acknowledgements FROM {role}; END IF; END $$")

def downgrade():
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT 1 FROM ims.change_schedule_acknowledgements)
    OR EXISTS (SELECT 1 FROM ims.change_details WHERE hold_previous_status IS NOT NULL)
    OR EXISTS (SELECT 1 FROM ims.change_schedule_revisions WHERE confirmed_at IS NOT NULL)
    THEN RAISE EXCEPTION 'Change scheduling history exists; use a forward migration'; END IF; END $$""")
    op.drop_table('change_schedule_acknowledgements',schema='ims')
    op.drop_constraint('ck_change_hold_previous','change_details',schema='ims',type_='check')
    op.drop_column('change_details','hold_reason',schema='ims')
    op.drop_column('change_details','hold_previous_status',schema='ims')
