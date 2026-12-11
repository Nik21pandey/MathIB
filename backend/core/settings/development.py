"""
Development settings for MathIB project.
"""

import sys
import dj_database_url
from .base import *

# Development mode
DEBUG = True

# Allowed hosts
ALLOWED_HOSTS = ['localhost', '127.0.0.1', '0.0.0.0', 'testserver']

# Database - Use Neon/PostgreSQL from DATABASE_URL when configured (keep tests isolated on SQLite)
DATABASE_URL = config('DATABASE_URL', default='')
RUNNING_TESTS = len(sys.argv) > 1 and sys.argv[1] == 'test'
if DATABASE_URL and not RUNNING_TESTS:
    DATABASES = {
        'default': dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=300,
            conn_health_checks=True,
            disable_server_side_cursors=True,
        )
    }
    DATABASES['default'].setdefault('OPTIONS', {}).setdefault('sslmode', 'require')
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }

# CORS - Allow all origins in development
CORS_ALLOW_ALL_ORIGINS = True

# Add debug toolbar
INSTALLED_APPS += ['debug_toolbar']
MIDDLEWARE += ['debug_toolbar.middleware.DebugToolbarMiddleware']
INTERNAL_IPS = ['127.0.0.1']

# Email - Console backend for development
EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'

# Disable some security features in development
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False

# Logging - More verbose in development
LOGGING['root']['level'] = 'DEBUG'
LOGGING['loggers']['django']['level'] = 'DEBUG'
