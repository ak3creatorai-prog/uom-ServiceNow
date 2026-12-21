import uuid
from datetime import datetime, timezone
from sqlalchemy import MetaData
from sqlalchemy.orm import declared_attr
from app.extensions import db

SCHEMA = "ims"

def uid():
    return uuid.uuid4()

def utcnow():
    return datetime.now(timezone.utc)

class InSchema:
    @declared_attr.directive
    def __table_args__(cls):
        return {"schema": SCHEMA}
