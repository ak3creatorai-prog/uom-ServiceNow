"""Non-destructive Change Request foundation.

Revision 0004; no operational Change workflow or default approver grants.
"""
from alembic import op
import sqlalchemy as sa

revision = '0004_change_request_foundation'
down_revision = '0003_dual_user_activation'
branch_labels = None
depends_on = None
SCHEMA = 'ims'
TICKET_CHECKS = {'ck_ticket_type_priority_status': ("(ticket_type = 'INCIDENT' AND priority_code IN ('P1','P2','P3','P4') AND status IN ('NEW','ASSIGNED','IN_PROGRESS','PENDING_INFORMATION','ON_HOLD','RESOLVED','REVIEW','CLOSED','CANCELLED')) OR (ticket_type = 'SERVICE_REQUEST' AND priority_code IN ('HIGH','MEDIUM','LOW') AND status IN ('NEW','ASSIGNED','IN_PROGRESS','ON_HOLD','COMPLETED','CANCELLED'))", "(ticket_type = 'INCIDENT' AND priority_code IN ('P1','P2','P3','P4') AND status IN ('NEW','ASSIGNED','IN_PROGRESS','PENDING_INFORMATION','ON_HOLD','RESOLVED','REVIEW','CLOSED','CANCELLED')) OR (ticket_type = 'SERVICE_REQUEST' AND priority_code IN ('HIGH','MEDIUM','LOW') AND status IN ('NEW','ASSIGNED','IN_PROGRESS','ON_HOLD','COMPLETED','CANCELLED')) OR (ticket_type = 'CHANGE_REQUEST' AND priority_code IN ('CRITICAL','HIGH','MEDIUM','LOW') AND status IN ('NEW','ASSESSMENT','PENDING_APPROVAL','APPROVED','SCHEDULED','IN_PROGRESS','ON_HOLD','ROLLED_BACK','REVIEW','CLOSED','CANCELLED'))"), 'ck_ticket_number_prefix': ("(ticket_type = 'INCIDENT' AND ticket_number ~ '^INC-[0-9]{6,}$') OR (ticket_type = 'SERVICE_REQUEST' AND ticket_number ~ '^SR-[0-9]{6,}$')", "(ticket_type = 'INCIDENT' AND ticket_number ~ '^INC-[0-9]{6,}$') OR (ticket_type = 'SERVICE_REQUEST' AND ticket_number ~ '^SR-[0-9]{6,}$') OR (ticket_type = 'CHANGE_REQUEST' AND ticket_number ~ '^CHG-[0-9]{6,}$')"), 'ck_ticket_assignee_required': ("status NOT IN ('ASSIGNED','IN_PROGRESS','PENDING_INFORMATION','ON_HOLD','RESOLVED','REVIEW') OR assignee_id IS NOT NULL", "(ticket_type <> 'CHANGE_REQUEST' AND (status NOT IN ('ASSIGNED','IN_PROGRESS','PENDING_INFORMATION','ON_HOLD','RESOLVED','REVIEW') OR assignee_id IS NOT NULL)) OR (ticket_type = 'CHANGE_REQUEST' AND (status NOT IN ('PENDING_APPROVAL','APPROVED','SCHEDULED','IN_PROGRESS','ROLLED_BACK','REVIEW','CLOSED') OR assignee_id IS NOT NULL))"), 'ck_incident_resolution_summary': ("status NOT IN ('RESOLVED','REVIEW','CLOSED') OR (resolution_summary IS NOT NULL AND length(btrim(resolution_summary)) > 0)", "ticket_type <> 'INCIDENT' OR status NOT IN ('RESOLVED','REVIEW','CLOSED') OR (resolution_summary IS NOT NULL AND length(btrim(resolution_summary)) > 0)"), 'ck_change_no_legacy_fields': (None, "ticket_type <> 'CHANGE_REQUEST' OR (environment IS NULL AND resolution_summary IS NULL AND resolved_at IS NULL AND completion_summary IS NULL AND completed_at IS NULL)"), 'ck_change_closed_at': (None, "ticket_type <> 'CHANGE_REQUEST' OR (status <> 'CLOSED' OR closed_at IS NOT NULL)"), 'ck_change_description_length': (None, "ticket_type <> 'CHANGE_REQUEST' OR length(description) <= 10000")}
MASTER_TABLES = ('change_environments', 'change_services')
NEW_TABLES = ('user_permissions', 'user_permission_history', *MASTER_TABLES,
              'change_details', 'change_affected_services')
PERMISSION_CHECK = "permission_code IN ('CHANGE_TECHNICAL_APPROVER','CHANGE_BUSINESS_APPROVER')"
TEXT_FIELDS = ('business_justification', 'implementation_plan', 'test_plan', 'rollback_plan',
               'rollback_criteria', 'risk_mitigation_plan', 'communication_plan', 'assessment_notes')


def user_fk(name, primary=False):
    return sa.Column(name, sa.Uuid(), sa.ForeignKey('ims.app_users.id', ondelete='RESTRICT'),
                     primary_key=primary, nullable=False)


def timestamp(name):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False)


def replace_check(table, name, condition):
    op.drop_constraint(name, table, type_='check', schema=SCHEMA)
    op.create_check_constraint(name, table, condition, schema=SCHEMA)


def upgrade():
    for name, (old, new) in TICKET_CHECKS.items():
        if old is not None:
            replace_check('tickets', name, new)
        else:
            op.create_check_constraint(name, 'tickets', new, schema=SCHEMA)
    for table, name in [('ticket_categories', 'ck_category_type'), ('ticket_number_counters', 'ck_counter_type')]:
        replace_check(table, name, "ticket_type IN ('INCIDENT','SERVICE_REQUEST','CHANGE_REQUEST')")
    op.execute("INSERT INTO ims.ticket_number_counters (ticket_type,last_number) VALUES ('CHANGE_REQUEST',0) ON CONFLICT (ticket_type) DO NOTHING")
    op.create_table('user_permissions',
        user_fk('user_id', True), sa.Column('permission_code', sa.String(40), primary_key=True),
        user_fk('granted_by'), timestamp('granted_at'),
        sa.CheckConstraint(PERMISSION_CHECK, name='ck_user_permission_code'), schema=SCHEMA)
    op.create_table('user_permission_history',
        sa.Column('id', sa.Uuid(), primary_key=True), user_fk('user_id'),
        sa.Column('permission_code', sa.String(40), nullable=False),
        sa.Column('action', sa.String(20), nullable=False),
        user_fk('actor_id'), timestamp('created_at'),
        sa.CheckConstraint(PERMISSION_CHECK, name='ck_permission_history_code'),
        sa.CheckConstraint("action IN ('GRANTED','REVOKED')", name='ck_permission_history_action'), schema=SCHEMA)
    op.create_index('ix_permission_history_user_time', 'user_permission_history', ['user_id','created_at'], schema=SCHEMA)
    for table in MASTER_TABLES:
        op.create_table(table,
            sa.Column('id', sa.Uuid(), primary_key=True),
            sa.Column('name', sa.String(150), nullable=False),
            sa.Column('description', sa.Text()), sa.Column('is_active', sa.Boolean(), nullable=False),
            user_fk('created_by'), timestamp('created_at'), user_fk('updated_by'), timestamp('updated_at'),
            sa.CheckConstraint("length(trim(name)) > 0", name='ck_'+table+'_name'), schema=SCHEMA)
        op.create_index('uq_'+table+'_name_ci', table, [sa.text('lower(name)')], unique=True, schema=SCHEMA)
    op.create_table('change_details',
        sa.Column('ticket_id', sa.Uuid(), primary_key=True),
        sa.Column('ticket_type', sa.String(20), nullable=False),
        sa.Column('change_type', sa.String(20), nullable=False),
        sa.Column('environment_id', sa.Uuid(), sa.ForeignKey('ims.change_environments.id', ondelete='RESTRICT'), nullable=False),
        *(sa.Column(field, sa.Text()) for field in TEXT_FIELDS),
        *(sa.Column(field, sa.String(10)) for field in ('technical_risk','business_impact','overall_risk','implementation_complexity')),
        sa.Column('expected_downtime_minutes', sa.Integer()), timestamp('created_at'), timestamp('updated_at'),
        sa.ForeignKeyConstraint(['ticket_id','ticket_type'], ['ims.tickets.id','ims.tickets.ticket_type'], name='fk_change_ticket_type', ondelete='RESTRICT'),
        sa.CheckConstraint("ticket_type = 'CHANGE_REQUEST'", name='ck_change_ticket_type'),
        sa.CheckConstraint("change_type IN ('NORMAL','EMERGENCY')", name='ck_change_type'),
        sa.CheckConstraint("technical_risk IN ('LOW','MEDIUM','HIGH')", name='ck_change_technical_risk'),
        sa.CheckConstraint("business_impact IN ('LOW','MEDIUM','HIGH')", name='ck_change_business_impact'),
        sa.CheckConstraint("overall_risk IN ('LOW','MEDIUM','HIGH','CRITICAL')", name='ck_change_overall_risk'),
        sa.CheckConstraint("implementation_complexity IN ('LOW','MEDIUM','HIGH')", name='ck_change_complexity'),
        sa.CheckConstraint("expected_downtime_minutes >= 0", name='ck_change_downtime'),
        sa.CheckConstraint(" AND ".join(f"({field} IS NULL OR length({field}) <= 10000)" for field in TEXT_FIELDS), name='ck_change_assessment_lengths'),
        schema=SCHEMA)
    op.create_index('ix_change_type_risk', 'change_details', ['change_type','overall_risk'], schema=SCHEMA)
    op.create_table('change_affected_services',
        sa.Column('ticket_id', sa.Uuid(), sa.ForeignKey('ims.change_details.ticket_id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('service_id', sa.Uuid(), sa.ForeignKey('ims.change_services.id', ondelete='RESTRICT'), primary_key=True),
        user_fk('added_by'), timestamp('added_at'), schema=SCHEMA)
    op.create_index('ix_change_affected_service', 'change_affected_services', ['service_id'], schema=SCHEMA)
    for table in NEW_TABLES:
        op.execute(f'REVOKE ALL ON ims.{table} FROM PUBLIC')
        # Local PostgreSQL does not necessarily have Supabase's API roles.
        for role in ('anon', 'authenticated'):
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN REVOKE ALL ON ims.{table} FROM {role}; END IF; END $$")


def downgrade():
    # No destructive downgrade after any Change configuration, permission or ticket exists.
    checks = [f'EXISTS (SELECT 1 FROM ims.{table})' for table in NEW_TABLES]
    checks += ["EXISTS (SELECT 1 FROM ims.tickets WHERE ticket_type='CHANGE_REQUEST')",
               "EXISTS (SELECT 1 FROM ims.ticket_categories WHERE ticket_type='CHANGE_REQUEST')",
               "EXISTS (SELECT 1 FROM ims.ticket_number_counters WHERE ticket_type='CHANGE_REQUEST' AND last_number>0)"]
    op.execute("DO $$ BEGIN IF " + " OR ".join(checks) +
               " THEN RAISE EXCEPTION 'Change Request data exists; use a forward migration rather than downgrade'; END IF; END $$")
    for table in reversed(NEW_TABLES):
        op.drop_table(table, schema=SCHEMA)
    op.execute("DELETE FROM ims.ticket_number_counters WHERE ticket_type='CHANGE_REQUEST'")
    for table, name in [('ticket_categories', 'ck_category_type'), ('ticket_number_counters', 'ck_counter_type')]:
        replace_check(table, name, "ticket_type IN ('INCIDENT','SERVICE_REQUEST')")
    for name, (old, new) in TICKET_CHECKS.items():
        if old is None:
            op.drop_constraint(name, 'tickets', type_='check', schema=SCHEMA)
        else:
            replace_check('tickets', name, old)
