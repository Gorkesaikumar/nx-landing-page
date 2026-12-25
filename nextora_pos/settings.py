"""
Django settings for nextora_pos project.
Nextora POS - Premium Sales Landing Page & E-commerce System
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(env_path: Path) -> None:
    """Lightweight stdlib loader for .env files (does not override existing env vars)."""
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding='utf-8').splitlines():
            line = raw_line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, val = line.split('=', 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


_load_dotenv(BASE_DIR / '.env')

SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', 'nextora-pos-insecure-prod-key-dev-stage-74928197')

DEBUG = os.environ.get('DEBUG', 'True').lower() in ('true', '1', 'yes')

ALLOWED_HOSTS = os.environ.get('ALLOWED_HOSTS', '*').split(',')

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'whitenoise.runserver_nostatic',
    'django.contrib.staticfiles',
    
    # Third party apps
    'rest_framework',
    'corsheaders',
    
    # Internal Nextora Apps
    'apps.products',
    'apps.orders',
    'apps.payments',
    'apps.shipping',
    'apps.analytics',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'nextora_pos.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'apps.products.context_processors.product_pricing_context',
            ],
        },
    },
]

WSGI_APPLICATION = 'nextora_pos.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
    }
}

# Optional PostgreSQL via DATABASE_URL if configured
DATABASE_URL = os.environ.get('DATABASE_URL')
if DATABASE_URL:
    import dj_database_url
    DATABASES['default'] = dj_database_url.parse(DATABASE_URL)

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-in'
TIME_ZONE = 'Asia/Kolkata'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_STORAGE = 'whitenoise.storage.CompressedManifestStaticFilesStorage'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# REST Framework Settings
REST_FRAMEWORK = {
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.AllowAny',
    ],
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
    ],
}

# CORS configuration
CORS_ALLOW_ALL_ORIGINS = True

# --- BUSINESS & CASHFREE CONFIGURATION ---
NEXTORA_BRAND = {
    'COMPANY_NAME': 'Nextora Creations',
    'PRODUCT_NAME': 'Nextora POS',
    'TAGLINE': 'Billing | Inventory | Reports',
    'SUPPORT_EMAIL': 'support@nextoracreations.co.in',
    'SUPPORT_PHONE': '+91 76749 81970',
    'WHATSAPP_NUMBER': '917674981970',
    'DEFAULT_ANNUAL_PRICE': 5499,
    'DEFAULT_ORIGINAL_PRICE': 5999,
    'HARDWARE_WORTH': 3000,
    'GST_PERCENTAGE': 18,
    'FREE_SHIPPING': True,
}

# Cashfree Payment Gateway Credentials (always from environment / .env)
CASHFREE_APP_ID = os.environ.get('CASHFREE_APP_ID', '').strip()
CASHFREE_SECRET_KEY = os.environ.get('CASHFREE_SECRET_KEY', '').strip()
CASHFREE_ENV = os.environ.get('CASHFREE_ENV', 'sandbox').strip().lower()  # 'sandbox' or 'production'
CASHFREE_API_VERSION = os.environ.get('CASHFREE_API_VERSION', '2026-01-01').strip()
CASHFREE_WEBHOOK_URL = os.environ.get('CASHFREE_WEBHOOK_URL', '').strip()
CASHFREE_RETURN_URL_BASE = os.environ.get('CASHFREE_RETURN_URL_BASE', '').strip().rstrip('/')

# Meta Ads Tracking Configuration
META_PIXEL_ID = os.environ.get('META_PIXEL_ID', '')
META_ACCESS_TOKEN = os.environ.get('META_ACCESS_TOKEN', '')
META_TEST_EVENT_CODE = os.environ.get('META_TEST_EVENT_CODE', '')
