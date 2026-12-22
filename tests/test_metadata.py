from sqlalchemy import CheckConstraint, ForeignKeyConstraint
from app.extensions import db
from app import create_app
from app.config import TestConfig

def test_metadata_contains_expected_tables():
    app = create_app(TestConfig)
    with app.app_context():
        assert len(db.metadata.tables) == 38
        assert all(t.schema == "ims" for t in db.metadata.tables.values())
        ticket = db.metadata.tables["ims.tickets"]
        assert "ticket_number" in ticket.c
        assert "version" in ticket.c
        assert any(isinstance(c, CheckConstraint) and c.name == "ck_ticket_type_priority_status" for c in ticket.constraints)

def test_health_does_not_require_database():
    app = create_app(TestConfig)
    result = app.test_client().get("/health")
    assert result.status_code == 200
    assert result.json["application"] == "UoM ServiceNow"
