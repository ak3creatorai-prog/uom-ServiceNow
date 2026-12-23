"""Use unhyphenated numbers for new tickets; retain legacy references."""
from alembic import op

revision = "0009_ticket_number_format"
down_revision = "0008_change_execution"
branch_labels = None
depends_on = None

OLD_CHECK = (
    "(ticket_type = 'INCIDENT' AND ticket_number ~ '^INC-[0-9]{6,}$') OR "
    "(ticket_type = 'SERVICE_REQUEST' AND ticket_number ~ '^SR-[0-9]{6,}$') OR "
    "(ticket_type = 'CHANGE_REQUEST' AND ticket_number ~ '^CHG-[0-9]{6,}$')"
)
NEW_CHECK = OLD_CHECK.replace("-[0-9]", "-?[0-9]")


def upgrade():
    op.drop_constraint("ck_ticket_number_prefix", "tickets", schema="ims", type_="check")
    op.create_check_constraint("ck_ticket_number_prefix", "tickets", NEW_CHECK, schema="ims")


def downgrade():
    # Do not silently rename or delete previously allocated ticket numbers.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM ims.tickets WHERE ticket_number NOT LIKE '%-%') THEN
                RAISE EXCEPTION 'Cannot downgrade: unhyphenated ticket numbers exist';
            END IF;
        END $$;
    """)
    op.drop_constraint("ck_ticket_number_prefix", "tickets", schema="ims", type_="check")
    op.create_check_constraint("ck_ticket_number_prefix", "tickets", OLD_CHECK, schema="ims")
