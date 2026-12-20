"""Tests for the LRU cache, search caching behaviour, and the GET /stats endpoint."""

import pytest
from fastapi.testclient import TestClient

from library_service import LibraryService
from lru_cache import LRUCache
from main import app, initialize_service
from seed import seed_catalog
from store import LoanRepository

CLEAN_CODE_ISBN = "978-0132350884"


class CountingBookRepo:
    """Wraps a book repository and counts how many times list() touches storage."""

    def __init__(self, inner) -> None:
        self._inner = inner
        self.list_calls = 0

    def add(self, book) -> None:
        self._inner.add(book)

    def get(self, isbn):
        return self._inner.get(isbn)

    def list(self):
        # Increment our spy counter every time a search scans the underlying repository.
        self.list_calls += 1
        return self._inner.list()


def build_service(cache: LRUCache | None):
    """Build a LibraryService wrapped with a CountingBookRepo so tests can verify cache hits."""
    book_repo, copy_repo = seed_catalog()
    counting = CountingBookRepo(book_repo)
    service = LibraryService(counting, copy_repo, LoanRepository(), search_cache=cache)
    return service, counting


# --- LRUCache Unit Tests ---


def test_lru_evicts_least_recently_used_entry() -> None:
    # Fill a 2-slot cache, touch "a" so "b" becomes the oldest, then add "c" -> "b" gets evicted.
    cache: LRUCache[str, int] = LRUCache(max_size=2)
    cache.put("a", 1)
    cache.put("b", 2)
    assert cache.get("a") == 1
    cache.put("c", 3)
    assert cache.get("b") is None
    assert cache.get("a") == 1
    assert cache.get("c") == 3
    assert len(cache) == 2


def test_lru_put_on_existing_key_refreshes_recency_without_growing() -> None:
    # Updating an existing key should refresh its recency just like a read, without increasing size.
    cache: LRUCache[str, int] = LRUCache(max_size=2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.put("a", 10)
    cache.put("c", 3)
    assert cache.get("a") == 10
    assert cache.get("b") is None


def test_lru_stats_track_hits_misses_and_hit_rate() -> None:
    # Verify one hit and one miss add up to a 0.5 hit rate.
    cache: LRUCache[str, int] = LRUCache(max_size=5)
    cache.put("a", 1)
    cache.get("a")  # hit
    cache.get("missing")  # miss
    stats = cache.stats()
    assert stats["hits"] == 1
    assert stats["misses"] == 1
    assert stats["hit_rate"] == 0.5
    assert stats["size"] == 1
    assert stats["max_size"] == 5


def test_lru_clear_empties_entries_but_keeps_counters() -> None:
    # Clearing cached entries drops stored values but preserves cumulative hit/miss stats.
    cache: LRUCache[str, int] = LRUCache(max_size=5)
    cache.put("a", 1)
    cache.get("a")
    cache.clear()
    assert len(cache) == 0
    assert cache.get("a") is None
    assert cache.hits == 1


def test_lru_rejects_non_positive_size() -> None:
    # Cache capacity must be at least 1.
    with pytest.raises(ValueError):
        LRUCache(max_size=0)


# --- Service-Level Search Caching Tests ---


def test_repeated_search_is_served_from_cache() -> None:
    # First search hits the repository; second search (even with different casing) comes from cache.
    service, counting = build_service(LRUCache(max_size=10))
    first = service.search_books("Clean Code")
    second = service.search_books("clean code")
    assert [b.isbn for b in first] == [b.isbn for b in second]
    assert counting.list_calls == 1


def test_checkout_invalidates_search_cache() -> None:
    # Checking out a book clears the cache, so the next search queries storage again.
    service, counting = build_service(LRUCache(max_size=10))
    service.search_books("Clean Code")
    service.checkout(CLEAN_CODE_ISBN, "Alice")
    service.search_books("Clean Code")
    assert counting.list_calls == 2


def test_return_invalidates_search_cache() -> None:
    # Returning a book also clears the cache, forcing a fresh storage lookup next time.
    service, counting = build_service(LRUCache(max_size=10))
    loan = service.checkout(CLEAN_CODE_ISBN, "Alice")
    service.search_books("Clean Code")
    service.return_copy(loan.loan_id)
    service.search_books("Clean Code")
    assert counting.list_calls == 2


def test_search_without_cache_always_queries_repository() -> None:
    # With search_cache=None, every search goes straight to the repository.
    service, counting = build_service(cache=None)
    service.search_books("Clean Code")
    service.search_books("Clean Code")
    assert counting.list_calls == 2
    assert service.cache_stats()["hits"] == 0


# --- GET /stats Endpoint Test ---


@pytest.fixture
def client():
    """Start a fresh in-memory TestClient so cache hit/miss counters begin at 0."""
    app.dependency_overrides.clear()
    initialize_service()
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_stats_endpoint_reports_cache_hits_and_misses(client: TestClient) -> None:
    # Perform one miss followed by one hit, then verify GET /stats reports 1 hit and 1 miss.
    client.get("/books/search", params={"q": "Clean Code"})
    client.get("/books/search", params={"q": "Clean Code"})
    stats = client.get("/stats").json()
    assert stats["hits"] == 1
    assert stats["misses"] == 1
    assert stats["max_size"] > 0
    assert 0.0 <= stats["hit_rate"] <= 1.0
