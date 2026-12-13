from pathlib import Path
import os
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Загружаем переменные из .env
load_dotenv(BASE_DIR / '.env')

# ============================================================
# БЕЗОПАСНОСТЬ
# ============================================================
SECRET_KEY = os.getenv('SECRET_KEY')

DEBUG = os.getenv('DEBUG', 'False') == 'True'

ALLOWED_HOSTS = os.getenv('ALLOWED_HOSTS', '').split(',')


# ============================================================
# ПРИЛОЖЕНИЯ
# ============================================================
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    'LeaderBoard.apps.LeaderboardConfig',
    'events.apps.EventsConfig',
    'evaluations.apps.EvaluationsConfig',
    'schedule.apps.ScheduleConfig',
    
    'rest_framework',
    'drf_spectacular',
    'corsheaders',
    'rest_framework_simplejwt',
    'rest_framework_simplejwt.token_blacklist',
    'django_celery_beat',
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'LeaderBoardTPU_Project.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'LeaderBoardTPU_Project.wsgi.application'


# ============================================================
# БАЗА ДАННЫХ
# ============================================================
DATABASES = {
    'default': {
        'ENGINE': os.getenv('DB_ENGINE', 'django.db.backends.postgresql'),
        'NAME': os.getenv('DB_NAME'),
        'USER': os.getenv('DB_USER'),
        'PASSWORD': os.getenv('DB_PASSWORD'),
        'HOST': os.getenv('DB_HOST', 'localhost'),
        'PORT': os.getenv('DB_PORT', '5432'),
    }
}


AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'Asia/Tomsk'

USE_I18N = True

USE_TZ = True


STATIC_URL = 'static/'
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'


# ============================================================
# CORS
# ============================================================
CORS_ORIGIN_ALLOW_ALL = os.getenv('CORS_ORIGIN_ALLOW_ALL', 'False') == 'True'


# ============================================================
# DRF
# ============================================================
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.AllowAny',
    ],
    'DEFAULT_THROTTLE_RATES': {'login': '10/hour'},
    # Добавляем пагинацию
    'DEFAULT_PAGINATION_CLASS': 'LeaderBoard.common.pagination.StandardResultsSetPagination',
    'PAGE_SIZE': 50,
    # Добавляем обработчик ошибок
    'EXCEPTION_HANDLER': 'LeaderBoard.common.exceptions.custom_exception_handler',
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
}

SPECTACULAR_SETTINGS = {
    'TITLE': 'LeaderBoard TPU API',
    'DESCRIPTION': 'API системы рейтинга студентов ИШИТР ТПУ',
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
    'COMPONENT_SPLIT_REQUEST': True,
    'TAGS': [
        {'name': 'auth', 'description': 'Аутентификация и профиль пользователя'},
        {'name': 'students', 'description': 'Студенты'},
        {'name': 'projects', 'description': 'Проекты'},
        {'name': 'teams', 'description': 'Команды'},
        {'name': 'leaderboard', 'description': 'Рейтинги'},
        {'name': 'activity', 'description': 'Активность'},
    ],
}


# ============================================================
# JWT
# ============================================================
from datetime import timedelta

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=30),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=30),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': True,
}


# ============================================================
# CELERY
# ============================================================
CELERY_BROKER_URL = os.getenv('CELERY_BROKER_URL', 'redis://localhost:6379/0')
CELERY_RESULT_BACKEND = os.getenv('CELERY_RESULT_BACKEND', 'redis://localhost:6379/0')
CELERY_TIMEZONE = os.getenv('CELERY_TIMEZONE', 'Europe/Moscow')
CELERY_BEAT_SCHEDULER = 'django_celery_beat.schedulers:DatabaseScheduler'
from celery.schedules import crontab
CELERY_BEAT_SCHEDULE = {
    'clear-expired-unavailability-reasons': {
        'task': 'schedule.clear_expired_unavailability_reasons',
        'schedule': crontab(hour=3, minute=30),
    },
    'expert-confirmation-reminders': {
        'task': 'events.send_expert_confirmation_reminders',
        'schedule': crontab(minute='*/15'),
    },
}

# SMTP values can be supplied through the Docker environment. Local runs print
# email bodies into the worker log instead of trying to contact an SMTP server.
EMAIL_BACKEND = os.getenv('EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend')
EMAIL_HOST = os.getenv('EMAIL_HOST', '')
EMAIL_PORT = int(os.getenv('EMAIL_PORT', '587'))
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
EMAIL_USE_TLS = os.getenv('EMAIL_USE_TLS', 'True') == 'True'
EMAIL_USE_SSL = os.getenv('EMAIL_USE_SSL', 'False') == 'True'
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', 'noreply@leaderboard.local')

# ============================================================
# ИНТЕГРАЦИИ С ВНЕШНИМИ API
# ============================================================

# API ТПУ
TPU_API_BASE_URL = os.getenv('TPU_API_BASE_URL', 'https://tpu.community.design/dev/api')
TPU_CLIENT_ID = os.getenv('TPU_CLIENT_ID', '')
TPU_CLIENT_SECRET = os.getenv('TPU_CLIENT_SECRET', '')
TPU_API_MOCK_MODE = os.getenv('TPU_API_MOCK_MODE', 'False') == 'True'
TPU_API_MOCK_PATH = Path(BASE_DIR) / 'mocks' / 'tpu'

# API Витрины
VITRINA_API_BASE_URL = os.getenv('VITRINA_API_BASE_URL', 'https://tpu.community.design/dev/api')
VITRINA_CLIENT_ID = os.getenv('VITRINA_CLIENT_ID', '')
VITRINA_CLIENT_SECRET = os.getenv('VITRINA_CLIENT_SECRET', '')
VITRINA_API_MOCK_MODE = os.getenv('VITRINA_API_MOCK_MODE', 'False') == 'True'
VITRINA_API_MOCK_PATH = Path(BASE_DIR) / 'mocks' / 'vitrina'


DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# ============================================================================
# REDIS CACHE (для маппинга tpu_user_id → login)
# ============================================================================

# Хост Redis: 'redis' в Docker, 'localhost' локально
REDIS_CACHE_HOST = os.getenv('REDIS_CACHE_HOST', 'redis')

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.redis.RedisCache',
        'LOCATION': f'redis://{REDIS_CACHE_HOST}:6379/1',  # БД 1 (БД 0 у Celery)
        'TIMEOUT': 60 * 60 * 24,  # TTL по умолчанию: 24 часа
    }
}

# Настройки кеша маппинга tpu_user_id → login
TPU_USER_CACHE_TTL = int(os.getenv('TPU_USER_CACHE_TTL', 60 * 60 * 24))  # 24 часа
TPU_USER_CACHE_PREFIX = 'tpu_user_to_login'

# =======================================================================
# HTTPS / proxy — включаются только в проде через env
# ============================================================================
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

SECURE_SSL_REDIRECT = os.getenv('SECURE_SSL_REDIRECT', 'False') == 'True'
SESSION_COOKIE_SECURE = os.getenv('SESSION_COOKIE_SECURE', 'False') == 'True'
CSRF_COOKIE_SECURE = os.getenv('CSRF_COOKIE_SECURE', 'False') == 'True'

SECURE_HSTS_SECONDS = int(os.getenv('SECURE_HSTS_SECONDS', '0'))
SECURE_HSTS_INCLUDE_SUBDOMAINS = os.getenv('SECURE_HSTS_INCLUDE_SUBDOMAINS', 'False') == 'True'
SECURE_HSTS_PRELOAD = os.getenv('SECURE_HSTS_PRELOAD', 'False') == 'True'

CSRF_TRUSTED_ORIGINS = [
    o.strip() for o in os.getenv(
        'CSRF_TRUSTED_ORIGINS',
        'http://localhost:8000,http://localhost:5173,http://127.0.0.1:8000'
    ).split(',') if o.strip()
]
