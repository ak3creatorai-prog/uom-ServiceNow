"""CLI backfill for incidents created before SLA implementation."""
import click
from flask.cli import with_appcontext
from sqlalchemy import select
from .extensions import db
from .models.ticket import Ticket
from .models.history import TicketStatusHistory
from .sla_engine import initialize, transition, cycles

@click.command('sla-backfill')
@with_appcontext
def sla_backfill():
    """Backfill incident SLA cycles from saved status history (idempotent)."""
    tickets = db.session.execute(select(Ticket).where(Ticket.ticket_type == 'INCIDENT').order_by(Ticket.created_at)).scalars().all()
    count = 0
    for ticket in tickets:
        if cycles(ticket):
            continue
        # initialize with NEW status; replay transitions to reconstruct historical pauses.
        original_status = ticket.status
        ticket.status = 'NEW'
        initialize(ticket)
        events = db.session.execute(select(TicketStatusHistory).where(TicketStatusHistory.ticket_id == ticket.id)
            .order_by(TicketStatusHistory.created_at, TicketStatusHistory.id)).scalars().all()
        for event in events:
            if event.from_status is None:
                continue
            action = {'RESOLVED':'resolve','REVIEW':'submit_review','CLOSED':'approve_review',
                      'CANCELLED':'cancel'}.get(event.to_status, 'reopen' if event.from_status in ('RESOLVED','REVIEW','CLOSED') and event.to_status=='IN_PROGRESS' else 'status')
            if event.from_status == 'REVIEW' and event.to_status == 'IN_PROGRESS':
                action = 'reject_review'
            transition(ticket, event.from_status, event.to_status, action, at=event.created_at)
        ticket.status = original_status
        db.session.commit()
        count += 1
    click.echo(f'Backfilled {count} incidents.')
