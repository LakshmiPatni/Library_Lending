"""Small thread-safe LRU cache built on a dict-backed OrderedDict."""

from collections import OrderedDict
from threading import Lock
from typing import Generic, Hashable, TypeVar

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")


class LRUCache(Generic[K, V]):
    """Least-recently-used cache with hit/miss counters.

    The OrderedDict keeps keys in recency order: the most recently used key is
    at the end, and the least recently used key is at the front, so eviction is
    a single popitem(last=False) call.
    """

    def __init__(self, max_size: int) -> None:
        if max_size < 1:
            raise ValueError("max_size must be at least 1.")
        self._max_size = max_size
        self._data: OrderedDict[K, V] = OrderedDict()
        self._lock = Lock()  # The API may call this from several threads at once.
        self.hits = 0
        self.misses = 0

    def get(self, key: K) -> V | None:
        """Return the cached value and mark it as most recently used, or None on a miss."""
        with self._lock:
            if key not in self._data:
                self.misses += 1
                return None
            self._data.move_to_end(key)
            self.hits += 1
            return self._data[key]

    def put(self, key: K, value: V) -> None:
        """Store a value, evicting the least recently used entry when over capacity."""
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            if len(self._data) > self._max_size:
                self._data.popitem(last=False)

    def clear(self) -> None:
        """Drop every cached entry. Hit and miss counters are kept."""
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def stats(self) -> dict[str, float | int]:
        """Return a snapshot of cache size and effectiveness."""
        with self._lock:
            lookups = self.hits + self.misses
            return {
                "hits": self.hits,
                "misses": self.misses,
                "size": len(self._data),
                "max_size": self._max_size,
                "hit_rate": round(self.hits / lookups, 3) if lookups else 0.0,
            }
