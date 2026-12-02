"""Configuration settings for the application"""
import os
from datetime import timedelta


def _default_data_dir():
    return os.getenv('DATA_DIR', '.')


class Config:
    """Base configuration"""
    SECRET_KEY = os.getenv('SECRET_KEY', 'rupees-finance-tracker-dev-secret-key')
    PERMANENT_SESSION_LIFETIME = timedelta(days=7)
    DATA_DIR = _default_data_dir()
    USERS_FILE = os.getenv('USERS_FILE') or os.path.join(DATA_DIR, 'users.json')
    USER_DATA_DIR = os.getenv('USER_DATA_DIR') or os.path.join(DATA_DIR, 'user_data')
    SITE_URL = os.getenv('SITE_URL', '').rstrip('/')
    GOOGLE_SITE_VERIFICATION = os.getenv('GOOGLE_SITE_VERIFICATION', '').strip()
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = os.getenv('SESSION_COOKIE_SECURE', 'false').lower() == 'true'


class DevelopmentConfig(Config):
    """Development configuration"""
    DEBUG = True
    TESTING = False


class ProductionConfig(Config):
    """Production configuration"""
    DEBUG = False
    TESTING = False
    SESSION_COOKIE_SECURE = True


class TestingConfig(Config):
    """Testing configuration"""
    DEBUG = False
    TESTING = True
