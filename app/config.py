import os
from datetime import timedelta

class Config:
    APP_ENV = os.getenv('APP_ENV', 'development').lower()
    SECRET_KEY = os.getenv('SECRET_KEY')
    SQLALCHEMY_DATABASE_URI = os.getenv('DATABASE_URL')
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {'pool_pre_ping': True}
    SESSION_TIMEOUT_MINUTES = int(os.getenv('SESSION_TIMEOUT_MINUTES', '30'))
    PERMANENT_SESSION_LIFETIME = timedelta(minutes=SESSION_TIMEOUT_MINUTES)
    # Manual requests update last_seen; passive refreshes must not rewrite cookies.
    SESSION_REFRESH_EACH_REQUEST = False
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = os.getenv('SESSION_COOKIE_SECURE', '1' if APP_ENV == 'production' else '0') == '1'
    MAX_CONTENT_LENGTH = 12 * 1024 * 1024  # 10 MB file plus multipart overhead
    SUPABASE_URL = os.getenv('SUPABASE_URL', '').rstrip('/')
    SUPABASE_ANON_KEY = os.getenv('SUPABASE_ANON_KEY', '')
    SUPABASE_SECRET_KEY = os.getenv('SUPABASE_SECRET_KEY', '')
    SUPABASE_ATTACHMENTS_BUCKET = os.getenv('SUPABASE_ATTACHMENTS_BUCKET', 'incident-attachments')
    PUBLIC_BASE_URL = os.getenv('PUBLIC_BASE_URL', 'http://127.0.0.1:5000').rstrip('/')

class TestConfig(Config):
    TESTING = True
    SECRET_KEY = 'test-only-key'
    SQLALCHEMY_DATABASE_URI = 'sqlite:///:memory:'
