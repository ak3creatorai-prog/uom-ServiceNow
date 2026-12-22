"""Support direct password setup, reset revocation and account audit history."""
from alembic import op
import sqlalchemy as sa

revision = '0003_dual_user_activation'
down_revision = '0002_activation_status'
branch_labels = None
depends_on = None

def upgrade():
    schema = 'ims'
    table = 'app_users'
    op.add_column(table, sa.Column('activation_method', sa.String(20)), schema=schema)
    op.add_column(table, sa.Column('must_change_password', sa.Boolean(), nullable=False, server_default=sa.false()), schema=schema)
    op.add_column(table, sa.Column('temporary_password_expires_at', sa.DateTime(timezone=True)), schema=schema)
    op.add_column(table, sa.Column('password_changed_at', sa.DateTime(timezone=True)), schema=schema)
    op.add_column(table, sa.Column('session_version', sa.Integer(), nullable=False, server_default='0'), schema=schema)
    op.execute("UPDATE ims.app_users SET activation_method = 'EMAIL', must_change_password = true, is_active = false WHERE activation_status = 'PENDING_ACTIVATION'")
    op.create_check_constraint('ck_user_activation_method', table, "activation_method IS NULL OR activation_method IN ('TEMPORARY','EMAIL')", schema=schema)
    op.create_table('user_security_audit',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('user_id', sa.Uuid(), sa.ForeignKey('ims.app_users.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('actor_id', sa.Uuid(), sa.ForeignKey('ims.app_users.id', ondelete='RESTRICT')),
        sa.Column('action', sa.String(60), nullable=False),
        sa.Column('method', sa.String(20)),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        schema=schema)
    op.create_index('ix_user_security_audit_user_time', 'user_security_audit', ['user_id', 'created_at'], schema=schema)
    # These rows are meaningful only under the new application workflow.
    op.execute('REVOKE ALL ON ims.user_security_audit FROM PUBLIC, anon, authenticated')

def downgrade():
    # Do not accidentally activate an unfinished temporary-password account.
    op.execute("UPDATE ims.app_users SET activation_status='INACTIVE', is_active=false WHERE activation_method='TEMPORARY'")
    op.drop_index('ix_user_security_audit_user_time', table_name='user_security_audit', schema='ims')
    op.drop_table('user_security_audit', schema='ims')
    op.drop_constraint('ck_user_activation_method', 'app_users', schema='ims')
    for column in ('session_version', 'password_changed_at', 'temporary_password_expires_at', 'must_change_password', 'activation_method'):
        op.drop_column('app_users', column, schema='ims')
