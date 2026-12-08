"""Bounded in-process cache. Entries contain generated values, never user files or output paths."""
from collections import OrderedDict
from hashlib import sha256
import marshal
from threading import Lock


def fingerprint(value):
    # Preserve declaration order: e.g. event registration and locale enum order are observable.
    # This fingerprint never leaves this process. Format 2 encodes by value,
    # independent of whether equal strings/objects happen to share an identity.
    return sha256(marshal.dumps(value, 2)).digest()


class PageCache:
    def __init__(self, capacity=32):
        self._entries = OrderedDict()
        self._capacity = capacity
        self._lock = Lock()

    def get_or_build(self, key, build):
        with self._lock:
            if key in self._entries:
                self._entries.move_to_end(key)
                return self._entries[key]
        result = build()
        with self._lock:
            self._entries[key] = result
            self._entries.move_to_end(key)
            if len(self._entries) > self._capacity:
                self._entries.popitem(last=False)
        return result
