"""Atomic fixed windows. Production workers share a Redis cache."""
from hashlib import sha256
from time import time

from django.core.cache import cache


def admit_login(address, username):
    window = int(time()) // 300
    for category, identity, limit in (("ip", address, 40), ("user", username.casefold(), 8)):
        digest = sha256(identity.encode()).hexdigest()
        key = f"sa:login:{window}:{category}:{digest}"
        cache.add(key, 0, timeout=310)
        if cache.incr(key) > limit:
            return False
    return True
