from flask import Flask, jsonify, request
from .config import Config
from .extensions import db, migrate

def create_app(config_object=None):
    app = Flask(__name__)
    app.config.from_object(config_object or Config)
    if not app.config.get('SQLALCHEMY_DATABASE_URI'):
        raise RuntimeError('DATABASE_URL is required. Refusing to fall back to SQLite.')
    if not app.config.get('SECRET_KEY'):
        raise RuntimeError('SECRET_KEY is required.')
    if app.config.get('APP_ENV') == 'production':
        if app.config.get('DEBUG') or not app.config.get('SESSION_COOKIE_SECURE'):
            raise RuntimeError('Production requires debug disabled and secure session cookies.')
        if len(app.config['SECRET_KEY']) < 32 or app.config['SECRET_KEY'].startswith('REPLACE_'):
            raise RuntimeError('Production SECRET_KEY must be a strong secret (32+ characters).')
        if not app.config.get('PUBLIC_BASE_URL', '').startswith('https://'):
            raise RuntimeError('Production PUBLIC_BASE_URL must use HTTPS.')
    db.init_app(app)
    from . import models  # noqa: F401
    migrate.init_app(app, db, compare_type=True, include_schemas=True)
    from .auth import auth_bp, csrf_token
    from .views import main_bp
    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    from .admin_management import admin_bp
    app.register_blueprint(admin_bp)
    from .incidents import incident_bp
    app.register_blueprint(incident_bp)
    from .service_requests import sr_bp
    app.register_blueprint(sr_bp)
    from .reports import reports_bp
    app.register_blueprint(reports_bp)
    from .sla_analytics import sla_analytics_bp
    app.register_blueprint(sla_analytics_bp)
    from .change_configuration import config_bp, api_bp
    app.register_blueprint(config_bp)
    app.register_blueprint(api_bp)
    from .changes import change_bp, api_bp as changes_api_bp
    app.register_blueprint(change_bp)
    app.register_blueprint(changes_api_bp)
    from .change_reports import bp as change_reports_bp, api as change_reports_api
    app.register_blueprint(change_reports_bp)
    app.register_blueprint(change_reports_api)
    from .sla_commands import sla_backfill
    app.cli.add_command(sla_backfill)
    app.jinja_env.globals['csrf_token'] = csrf_token

    @app.after_request
    def security_headers(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Content-Security-Policy'] = (
            "frame-ancestors 'none'; object-src 'none'; base-uri 'self'"
        )
        if request.path != '/health':
            response.headers['Cache-Control'] = 'no-store'
        if app.config.get('APP_ENV') == 'production':
            response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
        return response

    @app.get('/health')
    def health():
        return jsonify(application='UoM ServiceNow', status='ok', database='not_checked')

    return app
