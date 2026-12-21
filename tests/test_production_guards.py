from app import create_app
from app.config import TestConfig
from app.auth import csrf_check
from flask import session
from werkzeug.exceptions import BadRequest
import pytest

def test_security_headers():
    app = create_app(TestConfig)
    response = app.test_client().get('/health')
    assert response.headers['X-Frame-Options'] == 'DENY'
    assert response.headers['X-Content-Type-Options'] == 'nosniff'

def test_missing_csrf_tokens_rejected():
    app = create_app(TestConfig)
    with app.test_request_context('/login', method='POST', data={}):
        with pytest.raises(BadRequest):
            csrf_check()

def test_production_requires_secure_cookie():
    class BadProduction(TestConfig):
        APP_ENV = 'production'
        SESSION_COOKIE_SECURE = False
    with pytest.raises(RuntimeError, match='secure session cookies'):
        create_app(BadProduction)
