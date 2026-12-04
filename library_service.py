"""Service layer containing business rules for the library lending domain."""

from datetime import date, timedelta
from typing import Protocol, TypeVar
import uuid

from models import Book, Copy, Loan

LOAN_DURATION_DAYS = 14

T = TypeVar("T")


class Repository(Protocol[T]):
    """Minimal repository interface decouples service logic from storage details."""

    def add(self, item: T) -> None: ...

    def get(self, item_id: str) -> T | None: ...

    def list(self) -> list[T]: ...


class NoCopyAvailableError(Exception):
    """Raised when no available copy exists for the requested book ISBN."""


class LoanNotFoundError(Exception):
    """Raised when a loan ID does not exist in the loan repository."""


class LoanAlreadyReturnedError(Exception):
    """Raised when attempting to return a loan that was already returned."""


class LibraryService:
    """Coordinates book lending rules across book, copy, and loan repositories."""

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
        if not borrower_name.strip():
            raise ValueError("Borrower name must not be empty.")

        available_copy = next(
            (
                copy
                for copy in self._copy_repo.list()
                if copy.book.isbn == isbn and copy.is_available
            ),
            None,
        )
        if available_copy is None:
            raise NoCopyAvailableError(
                f"No available copy found for ISBN '{isbn}'."
            )

        checkout_date = today or date.today()
        available_copy.is_available = False
        self._copy_repo.add(available_copy)

        loan = Loan(
            loan_id=f"loan-{uuid.uuid4().hex[:8]}",
            copy=available_copy,
            borrower_name=borrower_name,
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
