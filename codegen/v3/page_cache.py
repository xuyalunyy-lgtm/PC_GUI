"""Bounded in-process cache. Entries contain generated values, never user files or output paths."""
from collections import OrderedDict
from hashlib import sha256
import marshal
from threading import Lock
from weakref import WeakSet

_ALL_CACHES = WeakSet()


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
        _ALL_CACHES.add(self)

    def clear(self):
        with self._lock:
            self._entries.clear()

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


def clear_all_caches():
    """Empty every page cache and the generator's memoized helpers.

    Entries are keyed by content, so they are only useful while the same
    project stays open. The editor calls this when it opens another project,
    so a closed project's lowered pages do not stay in memory.
    """
    for cache in list(_ALL_CACHES):
        cache.clear()
    from codegen.v3.lower import _lower_style_rules
    from domain.project import _validate_page_snapshot

    _lower_style_rules.cache_clear()
    _validate_page_snapshot.cache_clear()
