"""Small thread-safe LRU cache built on a dict-backed OrderedDict."""

from collections import OrderedDict
from threading import Lock
from typing import Generic, Hashable, TypeVar

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")


class LRUCache(Generic[K, V]):
    """Least-recently-used cache with hit/miss counters."""

    def __init__(self, max_size: int) -> None:
        # Refuse zero or negative sizes early so we never end up with a broken cache.
        if max_size < 1:
            raise ValueError("max_size must be at least 1.")

        # OrderedDict remembers insertion/access order: oldest (least used) stays at the
        # front, newest (most recently used) moves to the back.
        self._max_size = max_size
        self._data: OrderedDict[K, V] = OrderedDict()

        # Multiple API request threads can search at once, so a lock keeps reads/writes safe.
        self._lock = Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key: K) -> V | None:
        """Return the cached value and mark it as most recently used, or None on a miss."""
        with self._lock:
            # If the query isn't cached yet, count it as a miss and let the caller fetch it.
            if key not in self._data:
                self.misses += 1
                return None

            # Touching an existing key promotes it to the back so it won't be evicted next.
            self._data.move_to_end(key)
            self.hits += 1
            return self._data[key]

    def put(self, key: K, value: V) -> None:
        """Store a value, evicting the least recently used entry when over capacity."""
        with self._lock:
            # Save (or overwrite) the value and mark it as the freshest entry.
            self._data[key] = value
            self._data.move_to_end(key)

            # Once we exceed the size cap, drop the oldest untouched key from the front.
            if len(self._data) > self._max_size:
                self._data.popitem(last=False)

    def clear(self) -> None:
        """Drop every cached entry. Hit and miss counters are kept."""
        # Called whenever a book is checked out or returned so stale results aren't served,
        # while keeping total hits/misses intact for /stats.
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        # Report how many entries are currently sitting in the cache.
        with self._lock:
            return len(self._data)

    def stats(self) -> dict[str, float | int]:
        """Return a snapshot of cache size and effectiveness."""
        # Take a thread-safe snapshot of our counters and compute hit_rate without dividing by zero.
        with self._lock:
            lookups = self.hits + self.misses
            return {
                "hits": self.hits,
                "misses": self.misses,
                "size": len(self._data),
                "max_size": self._max_size,
                "hit_rate": round(self.hits / lookups, 3) if lookups else 0.0,
            }
