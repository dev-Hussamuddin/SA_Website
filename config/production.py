import os

from django.core.exceptions import ImproperlyConfigured

from .settings import *

DEBUG = False
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 31536000
if not os.environ.get("SA_ALLOWED_HOSTS") or "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured("Configure explicit SA_ALLOWED_HOSTS for production.")
if len(SECRET_KEY) < 50:
    raise ImproperlyConfigured("Configure a strong SA_SECRET_KEY.")
if not os.environ.get("SA_REDIS_URL"):
    raise ImproperlyConfigured("Configure the private shared rate-limit cache in SA_REDIS_URL.")
CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache",
                      "LOCATION": os.environ["SA_REDIS_URL"]}}
