"""Atomic fixed windows. Production workers share a Redis cache."""
from hashlib import sha256
from time import time

from django.core.cache import caches
from django.core.cache.backends.redis import RedisCache


class ThrottleUnavailable(Exception):
    pass


def admit_login(address, username):
    backend = caches["default"]
    if isinstance(backend, RedisCache):
        from redis.exceptions import RedisError
        try:
            return check_window(backend, address, username)
        except RedisError as exc:
            raise ThrottleUnavailable from exc
    return check_window(backend, address, username)


def check_window(cache, address, username):
    window = int(time()) // 300
    for category, identity, limit in (("ip", address, 40), ("user", username.casefold(), 8)):
        digest = sha256(identity.encode()).hexdigest()
        key = f"sa:login:{window}:{category}:{digest}"
        cache.add(key, 0, timeout=310)
        if cache.incr(key) > limit:
            return False
    return True
