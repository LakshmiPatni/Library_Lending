"""Domain models for the library lending service."""

from dataclasses import dataclass
from datetime import date


@dataclass
class Book:
    """Represents a book title in the library catalog."""

    title: str
    author: str
    isbn: str


@dataclass
class Copy:
    """Represents a physical copy of a book that can be lent out."""

    copy_id: str
    book: Book
    is_available: bool = True


@dataclass
class Loan:
    """Represents an active or completed loan of a book copy."""

    loan_id: str
    copy: Copy
    borrower_name: str
    due_date: date
    returned: bool = False


class NoCopyAvailableError(Exception):
    """Raised when no available copy exists for the requested book ISBN."""


class LoanNotFoundError(Exception):
    """Raised when a loan ID does not exist in the loan repository."""


class LoanAlreadyReturnedError(Exception):
    """Raised when attempting to return a loan that was already returned."""
