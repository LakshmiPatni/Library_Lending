"""In-memory repository implementations backed by plain Python dictionaries."""

from models import Book, Copy, Loan


class BookRepository:
    """In-memory store for Book entities keyed by ISBN."""

    def __init__(self) -> None:
        self._books: dict[str, Book] = {}

    def add(self, book: Book) -> None:
        """Store a book keyed by its ISBN."""
        self._books[book.isbn] = book

    def get(self, isbn: str) -> Book | None:
        """Return the book for the given ISBN, or None if not found."""
        return self._books.get(isbn)

    def list(self) -> list[Book]:
        """Return all stored books."""
        return list(self._books.values())


class CopyRepository:
    """In-memory store for Copy entities keyed by copy_id."""

    def __init__(self) -> None:
        self._copies: dict[str, Copy] = {}

    def add(self, copy: Copy) -> None:
        """Store a physical copy keyed by its copy_id."""
        self._copies[copy.copy_id] = copy

    def get(self, copy_id: str) -> Copy | None:
        """Return the copy for the given copy_id, or None if not found."""
        return self._copies.get(copy_id)

    def list(self) -> list[Copy]:
        """Return all stored copies."""
        return list(self._copies.values())


class LoanRepository:
    """In-memory store for Loan entities keyed by loan_id."""

    def __init__(self) -> None:
        self._loans: dict[str, Loan] = {}

    def add(self, loan: Loan) -> None:
        """Store a loan keyed by its loan_id."""
        self._loans[loan.loan_id] = loan

    def get(self, loan_id: str) -> Loan | None:
        """Return the loan for the given loan_id, or None if not found."""
        return self._loans.get(loan_id)

    def list(self) -> list[Loan]:
        """Return all stored loans."""
        return list(self._loans.values())
