"""New ticket numbering, legacy compatibility and counter continuity."""
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from app.extensions import db
from app.models import Ticket, TicketCategory, TicketNumberCounter
from app.models.sla import IncidentSlaCycle, SlaPolicy
from app.ticket_numbers import format_ticket_number
from test_change_foundation import foundation, create_ticket
from test_change_drafts import draft, create
from test_change_configuration import signed_client


@pytest.mark.parametrize("kind,prefix", [
    ("INCIDENT", "INC"), ("SERVICE_REQUEST", "SR"), ("CHANGE_REQUEST", "CHG")
])
def test_format(kind, prefix):
    assert format_ticket_number(kind, 1) == prefix + "000001"
    assert format_ticket_number(kind, 42) == prefix + "000042"
    assert format_ticket_number(kind, 1000000) == prefix + "1000000"


@pytest.mark.parametrize("kind,prefix", [
    ("INCIDENT", "INC"), ("SERVICE_REQUEST", "SR"), ("CHANGE_REQUEST", "CHG")
])
@pytest.mark.parametrize("separator", ["", "-"])
def test_constraint_accepts_both(foundation, kind, prefix, separator):
    ticket = create_ticket(foundation, ticket_type=kind,
                           ticket_number=prefix + separator + "000001")
    assert ticket.ticket_number == prefix + separator + "000001"


@pytest.mark.parametrize("number", ["INC000001", "CHG00001", "CHG--000001", "CHGABCDEF"])
def test_invalid_format(foundation, number):
    with pytest.raises(IntegrityError):
        create_ticket(foundation, ticket_number=number)


def test_creation_all_three_types(draft):
    ctx, change_data, _ = draft
    for m in (SlaPolicy, IncidentSlaCycle):
        m.__table__.create(db.engine)
    c = signed_client(ctx, "ADMIN")
    for kind, path, prefix in (
        ("INCIDENT", "/incidents/new", "INC"),
        ("SERVICE_REQUEST", "/service-requests/new", "SR"),
    ):
        cat = TicketCategory(name=kind, ticket_type=kind)
        db.session.add(cat)
        db.session.commit()
        data = dict(title="Test", description="Test", category_id=str(cat.id),
                    owning_team_id=str(ctx[2]), csrf_token="test-csrf")
        for expected in (1, 2):
            response = c.post(path, data=data)
            assert response.status_code == 302, response.data
            assert db.session.scalar(select(Ticket.ticket_number).where(
                Ticket.ticket_type == kind, Ticket.ticket_number == prefix + f"{expected:06d}"))
        assert db.session.get(TicketNumberCounter, kind).last_number == 2
    db.session.get(TicketNumberCounter, "CHANGE_REQUEST").last_number = 41
    db.session.commit()
    response = create(ctx, change_data)
    assert response.status_code == 201, response.json
    assert response.json["data"]["ticketNumber"] == "CHG000042"
    assert db.session.get(TicketNumberCounter, "CHANGE_REQUEST").last_number == 42
    assert len(db.session.scalars(select(IncidentSlaCycle)).all()) == 4
