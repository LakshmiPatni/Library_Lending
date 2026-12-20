"""Service layer containing business rules for the library lending domain."""

from datetime import date, timedelta
from typing import Protocol, TypeVar
import uuid

from lru_cache import LRUCache
from models import (
    Book,
    Copy,
    Loan,
    LoanAlreadyReturnedError,
    LoanNotFoundError,
    NoCopyAvailableError,
)

LOAN_DURATION_DAYS = 14
MAX_SEARCH_RESULTS = 10
T = TypeVar("T")


class Repository(Protocol[T]):
    """Minimal repository interface decoupling service logic from storage details."""

    # Any store (in-memory dict or SQLite) that supports these 3 methods can be plugged in.
    def add(self, item: T) -> None: ...

    def get(self, item_id: str) -> T | None: ...

    def list(self) -> list[T]: ...


class CopyStore(Repository[Copy], Protocol):
    """Copy repository that can also reserve a copy atomically (in memory or in SQLite)."""

    # Extends Repository[Copy] with an atomic "find + mark unavailable" step for concurrency safety.
    def claim_available_copy(self, isbn: str) -> Copy | None: ...


class LibraryService:
    """Coordinates lending rules and catalog queries across repositories."""

    def __init__(
        self,
        book_repo: Repository[Book],
        copy_repo: CopyStore,
        loan_repo: Repository[Loan],
        search_cache: LRUCache[str, tuple[Book, ...]] | None = None,
    ) -> None:
        # Store only repository interfaces (never raw SQL or dict internals) plus an optional cache.
        self._book_repo = book_repo
        self._copy_repo = copy_repo
        self._loan_repo = loan_repo
        self._search_cache = search_cache

    def checkout(
        self,
        isbn: str,
        borrower_name: str,
        today: date | None = None,
    ) -> Loan:
        """Check out an available copy for the ISBN and create a 14-day loan."""
        # Reject blank or whitespace-only borrower names before touching storage.
        clean_borrower = borrower_name.strip()
        if not clean_borrower:
            raise ValueError("Borrower name must not be empty.")

        # Atomically reserve a free copy so two concurrent requests can't grab the last one.
        clean_isbn = isbn.strip()
        copy = self._copy_repo.claim_available_copy(clean_isbn)
        if copy is None:
            raise NoCopyAvailableError(
                f"No available copy found for ISBN '{clean_isbn}'."
            )

        # Build the 14-day loan record and save it. If saving fails, release the copy back.
        checkout_date = today or date.today()
        loan = Loan(
            loan_id=f"loan-{uuid.uuid4().hex[:8]}",
            copy=copy,
            borrower_name=clean_borrower,
            due_date=checkout_date + timedelta(days=LOAN_DURATION_DAYS),
            returned=False,
        )
        try:
            self._loan_repo.add(loan)
        except Exception:
            copy.is_available = True
            self._copy_repo.add(copy)
            raise

        # Clear cached searches whenever catalog state changes, then return the new loan.
        self._invalidate_search_cache()
        return loan

    def return_copy(self, loan_id: str) -> Loan:
        """Mark a loan as returned and make its copy available again."""
        # Validate that the loan exists and hasn't already been returned.
        loan = self._loan_repo.get(loan_id)
        if loan is None:
            raise LoanNotFoundError(f"Loan '{loan_id}' was not found.")
        if loan.returned:
            raise LoanAlreadyReturnedError(
                f"Loan '{loan_id}' has already been returned."
            )

        # Mark the loan closed and put its physical copy back on the shelf.
        loan.returned = True
        loan.copy.is_available = True
        self._loan_repo.add(loan)
        self._copy_repo.add(loan.copy)

        # Drop stale search cache entries and hand back the updated loan.
        self._invalidate_search_cache()
        return loan

    def list_overdue(self, today: date | None = None) -> list[Loan]:
        """Return all unreturned loans whose due date is before the given date."""
        # Only include loans that are still out and strictly past their due date.
        reference_date = today or date.today()
        return [
            loan
            for loan in self._loan_repo.list()
            if not loan.returned and loan.due_date < reference_date
        ]

    def list_books(self) -> list[Book]:
        """Return all books in the catalog sorted deterministically by title."""
        # Keep catalog listings in predictable alphabetical order (case-insensitive) for pagination.
        return sorted(self._book_repo.list(), key=lambda book: book.title.lower())

    def get_loan(self, loan_id: str) -> Loan:
        """Fetch a loan by ID, raising LoanNotFoundError if it does not exist."""
        # Look up the loan and translate a missing record into our domain error.
        loan = self._loan_repo.get(loan_id)
        if loan is None:
            raise LoanNotFoundError(f"Loan '{loan_id}' was not found.")
        return loan

    def get_copy_counts(self) -> dict[str, tuple[int, int]]:
        """Return a mapping of ISBN -> (total_copies, available_copies) in one pass."""
        # Walk through all copies once and tally (total, available) per ISBN so the API
        # doesn't have to scan all copies separately for each book.
        counts: dict[str, list[int]] = {}
        for copy in self._copy_repo.list():
            entry = counts.setdefault(copy.book.isbn, [0, 0])
            entry[0] += 1
            if copy.is_available:
                entry[1] += 1
        return {isbn: (pair[0], pair[1]) for isbn, pair in counts.items()}

    def search_books(self, query: str) -> list[Book]:
        """Return up to 10 books ranked by relevance: exact title > partial title > author."""
        # Normalize whitespace and casing so "Clean " and "clean" share the same cache key.
        q = query.strip().lower()
        if not q:
            return []

        # Return cached matches right away if we've answered this query recently.
        if self._search_cache is not None:
            cached = self._search_cache.get(q)
            if cached is not None:
                return list(cached)

        # Otherwise score and rank from the repository, then save into the LRU cache.
        results = self._rank_books(q)
        if self._search_cache is not None:
            self._search_cache.put(q, tuple(results))
        return results

    def cache_stats(self) -> dict[str, float | int]:
        """Return hit/miss statistics for the search cache (zeros if caching is off)."""
        # If no cache was configured, return a zeroed-out stats dict instead of failing.
        if self._search_cache is None:
            return {"hits": 0, "misses": 0, "size": 0, "max_size": 0, "hit_rate": 0.0}
        return self._search_cache.stats()

    # --- Private helpers ---

    def _rank_books(self, q: str) -> list[Book]:
        # Score each book: +10 for exact title, +5 if title contains query, +3 if author matches.
        scored: list[tuple[int, Book]] = []
        for book in self._book_repo.list():
            score = 0
            title_lower = book.title.lower()
            author_lower = book.author.lower()

            if title_lower == q:
                score += 10
            elif q in title_lower:
                score += 5

            if q in author_lower:
                score += 3

            if score > 0:
                scored.append((score, book))

        # Sort highest score first and return at most the top 10 matches.
        ranked = sorted(scored, key=lambda item: item[0], reverse=True)
        return [book for _, book in ranked[:MAX_SEARCH_RESULTS]]

    def _invalidate_search_cache(self) -> None:
        # Wipe cached search results when enabled so nothing stale stays in memory.
        if self._search_cache is not None:
            self._search_cache.clear()
