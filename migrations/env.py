import logging
from logging.config import fileConfig
from flask import current_app
from alembic import context
from sqlalchemy import engine_from_config, pool

config = context.config
fileConfig(config.config_file_name)
logger = logging.getLogger("alembic.env")

def get_engine():
    try:
        return current_app.extensions['migrate'].db.get_engine()
    except (TypeError, AttributeError):
        return current_app.extensions['migrate'].db.engine

def get_metadata():
    return current_app.extensions['migrate'].db.metadata

def include_object(object, name, type_, reflected, compare_to):
    if type_ == "table":
        return object.schema == "ims"
    return True

def run_migrations_offline():
    context.configure(url=str(get_engine().url).replace('%','%%'), target_metadata=get_metadata(),
        literal_binds=True, dialect_opts={"paramstyle": "named"}, include_schemas=True,
        include_object=include_object)
    with context.begin_transaction():
        context.run_migrations()

def run_migrations_online():
    with get_engine().connect() as connection:
        context.configure(connection=connection, target_metadata=get_metadata(),
            include_schemas=True, include_object=include_object, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()

if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
