from datetime import date, timedelta  # date and timedelta help calculate due dates
from typing import Protocol, TypeVar  # Protocol and TypeVar let us describe store types cleanly
import uuid  # uuid generates random IDs for new loans

from models import (  # Import our data shapes and custom errors
    Book,  # Book catalog model
    Copy,  # Physical copy model
    Loan,  # Borrowing record model
    LoanAlreadyReturnedError,  # Raised if someone returns a loan twice
    LoanNotFoundError,  # Raised if a loan ID doesn't exist
    NoCopyAvailableError,  # Raised when no free copy is left
)

LOAN_DURATION_DAYS = 14  # Default loan period: 2 weeks
T = TypeVar("T")  # Generic type stand-in (Book, Copy, or Loan)


class Repository(Protocol[T]):  # Any store with these 3 methods fits here
    def add(self, item: T) -> None: ...  # Save or update an item
    def get(self, item_id: str) -> T | None: ...  # Find one item by ID, or None
    def list(self) -> list[T]: ...  # Return all stored items


class LibraryService:  # Holds the lending rules, not raw storage
    def __init__(
        self,  # Runs when creating LibraryService
        book_repo: Repository[Book],  # Store for books
        copy_repo: Repository[Copy],  # Store for physical copies
        loan_repo: Repository[Loan],  # Store for loans
    ) -> None:
        self._book_repo = book_repo  # Keep reference to book store
        self._copy_repo = copy_repo  # Keep reference to copy store
        self._loan_repo = loan_repo  # Keep reference to loan store

    def checkout(
        self,  # Borrow a book copy
        isbn: str,  # Which book title to borrow
        borrower_name: str,  # Who is borrowing it
        today: date | None = None,  # Optional date override for easy testing
    ) -> Loan:
        if not borrower_name.strip():  # Reject blank or spaces-only names
            raise ValueError("Borrower name must not be empty.")  # Complain clearly

        available_copy = next(  # Pick the first matching free copy, or None
            (
                copy  # Candidate copy
                for copy in self._copy_repo.list()  # Loop through all copies
                if copy.book.isbn == isbn and copy.is_available  # Right book + free
            ),
            None,  # Fallback when nothing matches
        )
        if available_copy is None:  # Nothing free on the shelf
            raise NoCopyAvailableError(f"No available copy found for ISBN '{isbn}'.")  # Stop checkout

        checkout_date = today or date.today()  # Use passed date or today's date
        available_copy.is_available = False  # Mark this copy as borrowed out
        self._copy_repo.add(available_copy)  # Save updated copy state

        loan = Loan(  # Build the new loan record
            loan_id=f"loan-{uuid.uuid4().hex[:8]}",  # Short unique loan ID
            copy=available_copy,  # Link the borrowed copy
            borrower_name=borrower_name,  # Save borrower's name
            due_date=checkout_date + timedelta(days=LOAN_DURATION_DAYS),  # Due 14 days later
            returned=False,  # Starts out not returned
        )
        self._loan_repo.add(loan)  # Save the loan in loan store
        return loan  # Hand back the created loan

    def return_copy(self, loan_id: str) -> Loan:  # Process returning a borrowed copy
        loan = self._loan_repo.get(loan_id)  # Look up the loan by ID
        if loan is None:  # ID wasn't found
            raise LoanNotFoundError(f"Loan '{loan_id}' was not found.")  # Clear error
        if loan.returned:  # Already returned earlier
            raise LoanAlreadyReturnedError(f"Loan '{loan_id}' has already been returned.")  # Block double return

        loan.returned = True  # Close out the loan
        loan.copy.is_available = True  # Put the copy back as available
        self._copy_repo.add(loan.copy)  # Save updated copy state
        self._loan_repo.add(loan)  # Save updated loan state
        return loan  # Return updated loan

    def list_overdue(self, today: date | None = None) -> list[Loan]:  # Find late unreturned loans
        reference_date = today or date.today()  # Use given date or today
        return [  # Build list of overdue loans
            loan  # Matching loan
            for loan in self._loan_repo.list()  # Check every loan
            if not loan.returned and loan.due_date < reference_date  # Still out and past due
        ]