import os

from django.core.exceptions import ImproperlyConfigured

from .settings import *

DEBUG = False
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 31536000
if not ALLOWED_HOSTS or not os.environ.get("SA_ALLOWED_HOSTS") or "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured("Configure explicit SA_ALLOWED_HOSTS for production.")
if len(SECRET_KEY) < 50 or len(set(SECRET_KEY)) < 5 or SECRET_KEY.startswith("django-insecure-"):
    raise ImproperlyConfigured("Configure a strong SA_SECRET_KEY.")
if not os.environ.get("SA_REDIS_URL"):
    raise ImproperlyConfigured("Configure the private shared rate-limit cache in SA_REDIS_URL.")
CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache",
                      "LOCATION": os.environ["SA_REDIS_URL"],
                      "KEY_PREFIX": "sa",
                      "OPTIONS": {"socket_connect_timeout": 2, "socket_timeout": 2}}}

# Keep OCR source documents on private storage across application releases.
if os.environ.get("SA_PRIVATE_MEDIA_ROOT"):
    MEDIA_ROOT = Path(os.environ["SA_PRIVATE_MEDIA_ROOT"]).resolve()
if MEDIA_ROOT == STATIC_ROOT or STATIC_ROOT in MEDIA_ROOT.parents or MEDIA_ROOT in STATIC_ROOT.parents:
    raise ImproperlyConfigured("Private uploads and public static files require separate directories.")
