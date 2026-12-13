"""Service layer containing business rules for the library lending domain."""

from datetime import date, timedelta
from typing import Protocol, TypeVar
import uuid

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

    def add(self, item: T) -> None: ...

    def get(self, item_id: str) -> T | None: ...

    def list(self) -> list[T]: ...


class LibraryService:
    """Coordinates lending rules and catalog queries across repositories."""

    def __init__(
        self,
        book_repo: Repository[Book],
        copy_repo: Repository[Copy],
        loan_repo: Repository[Loan],
    ) -> None:
        self._book_repo = book_repo
        self._copy_repo = copy_repo
        self._loan_repo = loan_repo

    def checkout(
        self,
        isbn: str,
        borrower_name: str,
        today: date | None = None,
    ) -> Loan:
        """Check out an available copy for the ISBN and create a 14-day loan."""
        clean_borrower = borrower_name.strip()
        if not clean_borrower:
            raise ValueError("Borrower name must not be empty.")

        clean_isbn = isbn.strip()
        available_copy = next(
            (
                copy
                for copy in self._copy_repo.list()
                if copy.book.isbn == clean_isbn and copy.is_available
            ),
            None,
        )
        if available_copy is None:
            raise NoCopyAvailableError(
                f"No available copy found for ISBN '{clean_isbn}'."
            )

        checkout_date = today or date.today()
        available_copy.is_available = False
        self._copy_repo.add(available_copy)

        loan = Loan(
            loan_id=f"loan-{uuid.uuid4().hex[:8]}",
            copy=available_copy,
            borrower_name=clean_borrower,
            due_date=checkout_date + timedelta(days=LOAN_DURATION_DAYS),
            returned=False,
        )
        self._loan_repo.add(loan)
        return loan

    def return_copy(self, loan_id: str) -> Loan:
        """Mark a loan as returned and make its copy available again."""
        loan = self._loan_repo.get(loan_id)
        if loan is None:
            raise LoanNotFoundError(f"Loan '{loan_id}' was not found.")
        if loan.returned:
            raise LoanAlreadyReturnedError(
                f"Loan '{loan_id}' has already been returned."
            )

        loan.returned = True
        loan.copy.is_available = True
        self._copy_repo.add(loan.copy)
        self._loan_repo.add(loan)
        return loan

    def list_overdue(self, today: date | None = None) -> list[Loan]:
        """Return all unreturned loans whose due date is before the given date."""
        reference_date = today or date.today()
        return [
            loan
            for loan in self._loan_repo.list()
            if not loan.returned and loan.due_date < reference_date
        ]

    def list_books(self) -> list[Book]:
        """Return all books in the catalog sorted deterministically by title."""
        return sorted(self._book_repo.list(), key=lambda book: book.title.lower())

    def get_loan(self, loan_id: str) -> Loan:
        """Fetch a loan by ID, raising LoanNotFoundError if it does not exist."""
        loan = self._loan_repo.get(loan_id)
        if loan is None:
            raise LoanNotFoundError(f"Loan '{loan_id}' was not found.")
        return loan

    def get_copy_counts(self) -> dict[str, tuple[int, int]]:
        """Return a mapping of ISBN -> (total_copies, available_copies) in one pass."""
        counts: dict[str, list[int]] = {}
        for copy in self._copy_repo.list():
            entry = counts.setdefault(copy.book.isbn, [0, 0])
            entry[0] += 1
            if copy.is_available:
                entry[1] += 1
        return {isbn: (pair[0], pair[1]) for isbn, pair in counts.items()}

    def search_books(self, query: str) -> list[Book]:
        """Return up to 10 books ranked by relevance: exact title > partial title > author."""
        q = query.strip().lower()
        if not q:
            return []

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

        ranked = sorted(scored, key=lambda item: item[0], reverse=True)
        return [book for _, book in ranked[:MAX_SEARCH_RESULTS]]
