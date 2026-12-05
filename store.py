from models import Book, Copy, Loan  # Bring in our domain models

class BookRepository:  # Memory store for books
    def __init__(self) -> None:  # Set up empty storage when created
        self._books: dict[str, Book] = {}  # Dict mapping ISBN -> Book

    def add(self, book: Book) -> None:  # Save or overwrite a book
        self._books[book.isbn] = book  # Use ISBN as the unique key

    def get(self, isbn: str) -> Book | None:  # Look up one book by ISBN
        return self._books.get(isbn)  # Returns Book or None if missing

    def list(self) -> list[Book]:  # Fetch all books in storage
        return list(self._books.values())  # New list of stored Book objects

class CopyRepository:  # Memory store for physical copies
    def __init__(self) -> None:  # Set up empty storage when created
        self._copies: dict[str, Copy] = {}  # Dict mapping copy_id -> Copy

    def add(self, copy: Copy) -> None:  # Save or overwrite a copy
        self._copies[copy.copy_id] = copy  # Use copy_id as the unique key

    def get(self, copy_id: str) -> Copy | None:  # Look up one copy by copy_id
        return self._copies.get(copy_id)  # Returns Copy or None if missing

    def list(self) -> list[Copy]:  # Fetch all copies in storage
        return list(self._copies.values())  # New list of stored Copy objects

class LoanRepository:  # Memory store for loans
    def __init__(self) -> None:  # Set up empty storage when created
        self._loans: dict[str, Loan] = {}  # Dict mapping loan_id -> Loan

    def add(self, loan: Loan) -> None:  # Save or overwrite a loan
        self._loans[loan.loan_id] = loan  # Use loan_id as the unique key

    def get(self, loan_id: str) -> Loan | None:  # Look up one loan by loan_id
        return self._loans.get(loan_id)  # Returns Loan or None if missing

    def list(self) -> list[Loan]:  # Fetch all loans in storage
        return list(self._loans.values())  # New list of stored Loan objects