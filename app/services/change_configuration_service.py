"""Shared validation for configuration pages and JSON API mutations."""
from sqlalchemy import select, func
from ..extensions import db
from ..models.catalog import TicketCategory, TicketSubcategory
from ..models.change import ChangeEnvironment, ChangeService

CHANGE_TYPE = 'CHANGE_REQUEST'
MASTER_MODELS = {'environments': ChangeEnvironment, 'services': ChangeService}


def _name(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 150:
        raise ValueError('Enter a name between 1 and 150 characters.')
    return value.strip()


def _active(value):
    if isinstance(value, bool):
        return value
    raise ValueError('isActive must be a boolean.')


def _description(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 10000:
        raise ValueError('Description must not exceed 10,000 characters.')
    return value.strip() or None


def get_record(model, record_id):
    stmt = select(model).where(model.id == record_id)
    if model is TicketCategory:
        stmt = stmt.where(model.ticket_type == CHANGE_TYPE)
    if model is TicketSubcategory:
        stmt = stmt.join(TicketCategory, TicketCategory.id == model.category_id).where(TicketCategory.ticket_type == CHANGE_TYPE)
    record = db.session.scalar(stmt.with_for_update(of=model))
    if record is None:
        raise LookupError('Configuration record not found.')
    return record


def save_configuration(model, data, actor_id, record_id=None, category_id=None):
    if not isinstance(data, dict):
        raise ValueError('Expected configuration object.')
    allowed = {'name', 'isActive'} | ({'description'} if model in MASTER_MODELS.values() else set())
    if not set(data) <= allowed:
        raise ValueError('Unsupported configuration field.')
    row = get_record(model, record_id) if record_id else None
    if model is TicketSubcategory:
        parent = get_record(TicketCategory, row.category_id if row else category_id)
        if not parent.is_active and (not row or data.get('isActive') is True):
            raise ValueError('Activate the parent category first.')
    name = _name(data.get('name', row.name if row else None))
    active = _active(data.get('isActive', row.is_active if row else True))
    q = select(model.id).where(func.lower(model.name) == name.lower())
    if model is TicketCategory:
        q = q.where(model.ticket_type == CHANGE_TYPE)
    if model is TicketSubcategory:
        q = q.where(model.category_id == parent.id)
    if row:
        q = q.where(model.id != row.id)
    if db.session.scalar(q):
        raise ValueError('A record with this name already exists.')
    if not row:
        row = model()
        if model is TicketCategory:
            row.ticket_type = CHANGE_TYPE
        elif model is TicketSubcategory:
            row.category_id = parent.id
        else:
            row.created_by = actor_id
        db.session.add(row)
    row.name, row.is_active = name, active
    if model in MASTER_MODELS.values():
        row.description = _description(data.get('description', row.description))
        row.updated_by = actor_id
    db.session.flush()
    return row


def serialise(row):
    value = {'id': str(row.id), 'name': row.name, 'isActive': row.is_active}
    if isinstance(row, TicketSubcategory):
        value['categoryId'] = str(row.category_id)
    if isinstance(row, (ChangeEnvironment, ChangeService)):
        value['description'] = row.description
    return value


def catalogue(active_only=False):
    cats = select(TicketCategory).where(TicketCategory.ticket_type == CHANGE_TYPE)
    if active_only:
        cats = cats.where(TicketCategory.is_active.is_(True))
    categories = db.session.scalars(cats.order_by(TicketCategory.name)).all()
    subs = select(TicketSubcategory).where(TicketSubcategory.category_id.in_([c.id for c in categories]))
    if active_only:
        subs = subs.where(TicketSubcategory.is_active.is_(True))
    result = {'categories': [serialise(c) for c in categories],
              'subcategories': [serialise(s) for s in db.session.scalars(subs.order_by(TicketSubcategory.name))]}
    for key, model in MASTER_MODELS.items():
        query = select(model)
        if active_only:
            query = query.where(model.is_active.is_(True))
        result[key] = [serialise(r) for r in db.session.scalars(query.order_by(model.name))]
    return result
