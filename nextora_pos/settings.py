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

SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY') or os.environ.get(
    'SECRET_KEY', 'nextora-pos-insecure-prod-key-dev-stage-74928197'
)

DEBUG = os.environ.get('DEBUG', 'True').lower() in ('true', '1', 'yes')

ALLOWED_HOSTS = [
    h.strip()
    for h in os.environ.get('ALLOWED_HOSTS', 'products.nextoracreations.co.in,localhost,127.0.0.1').split(',')
    if h.strip()
]

CSRF_TRUSTED_ORIGINS = [
    o.strip()
    for o in os.environ.get(
        'CSRF_TRUSTED_ORIGINS',
        'https://products.nextoracreations.co.in,http://localhost:8000,http://127.0.0.1:8000',
    ).split(',')
    if o.strip()
]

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
    'apps.licensing',
    'apps.accounts',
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
                'apps.accounts.context_processors.admin_portal_context',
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
DATABASE_URL = os.environ.get('DATABASE_URL', '').strip()
if DATABASE_URL:
    import dj_database_url
    DATABASES['default'] = dj_database_url.parse(
        DATABASE_URL,
        conn_max_age=int(os.environ.get('DB_CONN_MAX_AGE', '60')),
        conn_health_checks=True,
        ssl_require=os.environ.get('DB_SSL_REQUIRE', 'False').lower() in ('true', '1', 'yes'),
    )
    DATABASES['default'].setdefault('OPTIONS', {})
    DATABASES['default']['OPTIONS'].setdefault('connect_timeout', 5)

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

# Media uploads (persistent volume locally; ready for optional S3 bucket via django-storages/boto3)
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
AWS_STORAGE_BUCKET_NAME = os.environ.get('AWS_STORAGE_BUCKET_NAME', '').strip()
AWS_S3_REGION_NAME = os.environ.get('AWS_S3_REGION_NAME', 'ap-south-1').strip()
USE_S3_MEDIA = os.environ.get('USE_S3_MEDIA', 'False').lower() in ('true', '1', 'yes')

# Email Configuration (optional SMTP for production notifications)
EMAIL_BACKEND = os.environ.get(
    'EMAIL_BACKEND',
    'django.core.mail.backends.console.EmailBackend'
    if DEBUG
    else 'django.core.mail.backends.smtp.EmailBackend',
)
EMAIL_HOST = os.environ.get('EMAIL_HOST', '').strip()
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', 'True').lower() in ('true', '1', 'yes')
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '').strip()
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '').strip()
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'support@nextoracreations.co.in').strip()

# Structured stdout/stderr logging (rotated by Docker / journald)
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'standard': {
            'format': '%(asctime)s [%(levelname)s] %(name)s: %(message)s',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'standard',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': os.environ.get('DJANGO_LOG_LEVEL', 'INFO'),
    },
    'loggers': {
        'django.security': {
            'handlers': ['console'],
            'level': 'WARNING',
            'propagate': False,
        },
    },
}

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# REST Framework Settings
REST_FRAMEWORK = {
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.AllowAny',
    ],
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'order_create': os.environ.get('THROTTLE_ORDER_CREATE', '10/min'),
        'order_verify': os.environ.get('THROTTLE_ORDER_VERIFY', '30/min'),
        'order_track': os.environ.get('THROTTLE_ORDER_TRACK', '15/min'),
        'payment_simulate': os.environ.get('THROTTLE_PAYMENT_SIMULATE', '20/min'),
    },
}

# CORS configuration (strict allowlist in production; open only in DEBUG)
CORS_ALLOW_ALL_ORIGINS = DEBUG
if not DEBUG:
    CORS_ALLOWED_ORIGINS = [
        o.strip()
        for o in os.environ.get('CORS_ALLOWED_ORIGINS', 'https://products.nextoracreations.co.in').split(',')
        if o.strip()
    ]

# Production HTTPS / Cookie / Header Hardening (active when DEBUG=False)
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SESSION_COOKIE_HTTPONLY = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'DENY'
if not DEBUG:
    SECURE_SSL_REDIRECT = os.environ.get('SECURE_SSL_REDIRECT', 'True').lower() in ('true', '1', 'yes')
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = int(os.environ.get('SECURE_HSTS_SECONDS', '31536000'))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = False

# --- BUSINESS & CASHFREE CONFIGURATION ---
NEXTORA_BRAND = {
    'COMPANY_NAME': 'Nextora Creations',
    'PRODUCT_NAME': 'Nextora POS',
    'TAGLINE': 'Billing | Inventory | Reports',
    'SUPPORT_EMAIL': 'support@nextoracreations.co.in',
    'SUPPORT_PHONE': '+91 76749 81970',
    'WHATSAPP_NUMBER': '917674981970',
    'DEFAULT_ANNUAL_PRICE': 5499,
    'DEFAULT_ORIGINAL_PRICE': 8000,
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

# Central Licensing Server (Ed25519 signing key strictly in env — never commit!)
LICENSING_ED25519_PRIVATE_KEY_B64 = os.environ.get('LICENSING_ED25519_PRIVATE_KEY_B64', '').strip()
LICENSING_ED25519_PUBLIC_KEY_B64 = os.environ.get('LICENSING_ED25519_PUBLIC_KEY_B64', '').strip()
LICENSING_ED25519_FINGERPRINT = os.environ.get('LICENSING_ED25519_FINGERPRINT', '').strip()
LICENSING_ADMIN_API_TOKEN = os.environ.get('LICENSING_ADMIN_API_TOKEN', '').strip()
LICENSING_OTP_PROVIDER = os.environ.get('LICENSING_OTP_PROVIDER', 'console').strip().lower()
LICENSING_OFFLINE_GRACE_DAYS = int(os.environ.get('LICENSING_OFFLINE_GRACE_DAYS', '30'))
LICENSING_MAX_REPLACEMENTS_PER_30_DAYS = int(os.environ.get('LICENSING_MAX_REPLACEMENTS_PER_30_DAYS', '3'))
