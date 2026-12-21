"""Track invitation/password setup separately from login access."""
from alembic import op
import sqlalchemy as sa
revision = '0002_activation_status'
down_revision = '0001_initial'
branch_labels = None
depends_on = None

def upgrade():
    op.add_column('app_users', sa.Column('activation_status', sa.String(20), nullable=False, server_default='ACTIVE'), schema='ims')
    op.add_column('app_users', sa.Column('activation_requested_at', sa.DateTime(timezone=True), nullable=True), schema='ims')
    op.execute("UPDATE ims.app_users SET activation_status = 'INACTIVE' WHERE is_active = false")
    op.alter_column('app_users', 'activation_status', server_default=None, schema='ims')
    op.create_check_constraint('ck_user_activation_status', 'app_users', "activation_status IN ('ACTIVE','INACTIVE','PENDING_ACTIVATION','DELETED')", schema='ims')

def downgrade():
    op.drop_constraint('ck_user_activation_status', 'app_users', schema='ims')
    op.drop_column('app_users', 'activation_requested_at', schema='ims')
    op.drop_column('app_users', 'activation_status', schema='ims')
