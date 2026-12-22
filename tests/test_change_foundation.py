"""Offline PostgreSQL migration tests and isolated SQLite constraint analogues.

No external database URLs or credentials are used.
"""
import re
import pytest
from sqlalchemy import text
from sqlalchemy.schema import CreateTable
from sqlalchemy.exc import IntegrityError
from flask_migrate import upgrade
from app import create_app
from app.config import TestConfig
from app.extensions import db
from app.models import (AppUser, Team, Ticket, TicketCategory, TicketSubcategory, TicketNumberCounter,
                        ChangeDetail, ChangeEnvironment, ChangeService, ChangeAffectedService,
                        UserPermission, UserPermissionHistory, UserTeam, UserSecurityAudit, ChangeScheduleRevision, ChangeApprovalCycle, ChangeApprovalDecision, ChangeScheduleAcknowledgement, ChangeExecution, ChangeImplementer, ChangeClarification, ChangeLink, TicketAttachment)


@pytest.fixture
def foundation():
    app = create_app(TestConfig)
    with app.app_context():
        with db.engine.begin() as conn:
            conn.execute(text("ATTACH DATABASE ':memory:' AS ims"))
            conn.execute(text('PRAGMA foreign_keys=ON'))
            conn.connection.driver_connection.create_function('btrim', 1, lambda v: v.strip() if v else v)
            for model in (AppUser, Team, TicketCategory, TicketSubcategory, TicketNumberCounter,
                          UserTeam, UserSecurityAudit, UserPermission, UserPermissionHistory,
                          ChangeEnvironment, ChangeService, Ticket, ChangeDetail, ChangeScheduleRevision, ChangeAffectedService, ChangeApprovalCycle, ChangeApprovalDecision, ChangeScheduleAcknowledgement, ChangeExecution, ChangeImplementer, ChangeClarification, ChangeLink, TicketAttachment):
                if model is Ticket:
                    # SQLite has REGEXP instead of PostgreSQL's ~; SQLAlchemy supplies the regexp function.
                    ddl = str(CreateTable(model.__table__).compile(dialect=conn.dialect)).replace(' ~ ', ' REGEXP ')
                    conn.exec_driver_sql(ddl)
                else:
                    model.__table__.create(conn)
        from uuid import uuid4
        users = {}
        for role in ('ADMIN','AGENT','VIEWER'):
            user = AppUser(username=role.lower(), email=role.lower()+'@example.test',
                           display_name=role, role=role, auth_user_id=uuid4())
            db.session.add(user)
            db.session.flush()
            users[role] = user.id
        team = Team(name='Test team')
        db.session.add(team)
        db.session.commit()
        yield app, users, team.id


def test_offline_postgresql_migration(capsys):
    class Offline(TestConfig):
        # Offline SQL generation ONLY. No connection is opened.
        SQLALCHEMY_DATABASE_URI = 'postgresql+psycopg://localhost/unow_offline_only'
    app = create_app(Offline)
    with app.app_context():
        upgrade(revision='0003_dual_user_activation:0004_change_request_foundation', sql=True)
    sql = capsys.readouterr().out
    assert sql.count('CREATE TABLE ims.') == 6
    assert '0004_change_request_foundation' in sql
    assert 'ON CONFLICT (ticket_type) DO NOTHING' in sql
    assert 'REVOKE ALL ON ims.change_details FROM PUBLIC' in sql
    assert 'DELETE FROM' not in sql and 'DROP TABLE' not in sql
    for table in ('user_permissions','user_permission_history','change_environments','change_services','change_details','change_affected_services'):
        assert 'CREATE TABLE ims.' + table in sql


def create_ticket(ctx, **overrides):
    _, users, team_id = ctx
    kind = overrides.pop('ticket_type', 'CHANGE_REQUEST')
    cat = TicketCategory(name='Test '+kind, ticket_type=kind)
    db.session.add(cat)
    db.session.flush()
    fields = dict(ticket_type=kind, ticket_number={'CHANGE_REQUEST':'CHG','INCIDENT':'INC','SERVICE_REQUEST':'SR'}[kind]+'-000001',
                  title='Title', description='Description', status='NEW',
                  priority_code='P3' if kind=='INCIDENT' else 'MEDIUM',
                  category_id=cat.id, created_by=users['ADMIN'], owning_team_id=team_id)
    fields.update(overrides)
    ticket = Ticket(**fields)
    db.session.add(ticket)
    db.session.flush()
    return ticket


@pytest.mark.parametrize('fields', [{'priority_code':'P1'}, {'status':'ASSIGNED'}, {'ticket_number':'INC-000001'},
                                   {'status':'PENDING_APPROVAL'}, {'description':'x'*10001},
                                   {'resolution_summary':'invalid legacy value'}])
def test_invalid_change_ticket_constraints(foundation, fields):
    with pytest.raises(IntegrityError):
        create_ticket(foundation, **fields)


def test_hold_without_assignee_and_change_review(foundation):
    _, users, _ = foundation
    ticket = create_ticket(foundation, status='ON_HOLD')
    assert ticket.assignee_id is None
    ticket.status = 'REVIEW'
    ticket.assignee_id = users['AGENT']
    db.session.flush()
    assert ticket.resolution_summary is None


def test_incident_review_requires_resolution(foundation):
    _, users, _ = foundation
    with pytest.raises(IntegrityError):
        create_ticket(foundation, ticket_type='INCIDENT', status='REVIEW', assignee_id=users['AGENT'])


def test_service_request_completed_requires_summary(foundation):
    with pytest.raises(IntegrityError):
        create_ticket(foundation, ticket_type='SERVICE_REQUEST', status='COMPLETED')


def test_change_category_fk(foundation):
    cat = TicketCategory(name='INC only', ticket_type='INCIDENT')
    db.session.add(cat)
    db.session.flush()
    with pytest.raises(IntegrityError):
        create_ticket(foundation, category_id=cat.id)


def add_environment(ctx):
    _, users, _ = ctx
    env = ChangeEnvironment(name='UAT', created_by=users['ADMIN'], updated_by=users['ADMIN'])
    db.session.add(env)
    db.session.flush()
    return env


def test_change_details_cannot_reference_incident(foundation):
    ticket = create_ticket(foundation, ticket_type='INCIDENT')
    env = add_environment(foundation)
    db.session.add(ChangeDetail(ticket_id=ticket.id, environment_id=env.id))
    with pytest.raises(IntegrityError):
        db.session.flush()


def test_negative_downtime(foundation):
    ticket = create_ticket(foundation)
    env = add_environment(foundation)
    db.session.add(ChangeDetail(ticket_id=ticket.id, environment_id=env.id, expected_downtime_minutes=-1))
    with pytest.raises(IntegrityError):
        db.session.flush()


def test_unique_affected_service(foundation):
    _, users, _ = foundation
    ticket, env = create_ticket(foundation), add_environment(foundation)
    db.session.add(ChangeDetail(ticket_id=ticket.id, environment_id=env.id))
    service = ChangeService(name='Database', created_by=users['ADMIN'], updated_by=users['ADMIN'])
    db.session.add(service)
    db.session.flush()
    db.session.add_all([ChangeAffectedService(ticket_id=ticket.id, service_id=service.id, added_by=users['ADMIN']) for _ in range(2)])
    with pytest.raises(IntegrityError):
        db.session.flush()
