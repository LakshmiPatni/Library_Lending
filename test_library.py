from datetime import date, timedelta  # date and timedelta help test due dates and overdue dates

import pytest  # Testing tool for assertions and checking expected errors

from library_service import LOAN_DURATION_DAYS, LibraryService  # Lending rules and 14-day rule
from models import (  # Models and custom exceptions under test
    Book,  # Book model
    Copy,  # Physical copy model
    Loan,  # Loan model
    LoanAlreadyReturnedError,  # Error for double return
    LoanNotFoundError,  # Error for missing loan ID
    NoCopyAvailableError,  # Error when no free copy exists
)
from store import BookRepository, CopyRepository, LoanRepository  # In-memory stores


@pytest.fixture  # Reusable test data helper for a sample book
def sample_book() -> Book:
    return Book(  # Create one book to reuse across tests
        title="Clean Architecture",  # Book title
        author="Robert C. Martin",  # Author name
        isbn="978-0134494166",  # ISBN key
    )


@pytest.fixture  # Reusable fresh service + repos + 2 copies per test
def library_setup(sample_book: Book):
    book_repo = BookRepository()  # Fresh book store
    copy_repo = CopyRepository()  # Fresh copy store
    loan_repo = LoanRepository()  # Fresh loan store

    book_repo.add(sample_book)  # Put sample book into book store
    copy_1 = Copy(copy_id="copy-1", book=sample_book, is_available=True)  # First available copy
    copy_2 = Copy(copy_id="copy-2", book=sample_book, is_available=True)  # Second available copy
    copy_repo.add(copy_1)  # Save copy-1
    copy_repo.add(copy_2)  # Save copy-2

    service = LibraryService(  # Wire up service with fresh stores
        book_repo=book_repo,  # Book store
        copy_repo=copy_repo,  # Copy store
        loan_repo=loan_repo,  # Loan store
    )
    return service, book_repo, copy_repo, loan_repo, sample_book  # Hand back test pieces


def test_repositories_add_get_list(sample_book: Book) -> None:  # Check basic CRUD on all 3 stores
    book_repo = BookRepository()  # Empty book store
    copy_repo = CopyRepository()  # Empty copy store
    loan_repo = LoanRepository()  # Empty loan store

    book_repo.add(sample_book)  # Add a book
    copy = Copy(copy_id="c-1", book=sample_book)  # Create a copy (defaults to available)
    copy_repo.add(copy)  # Add the copy
    loan = Loan(  # Create a sample loan
        loan_id="l-1",  # Loan ID
        copy=copy,  # Borrowed copy
        borrower_name="Alice",  # Borrower
        due_date=date(2026, 12, 18),  # Sample due date
    )
    loan_repo.add(loan)  # Add the loan

    assert book_repo.get(sample_book.isbn) == sample_book  # Found saved book
    assert book_repo.get("missing-isbn") is None  # Unknown ISBN returns None
    assert book_repo.list() == [sample_book]  # Listed books match

    assert copy_repo.get("c-1") == copy  # Found saved copy
    assert copy_repo.get("missing-copy") is None  # Unknown copy returns None
    assert copy_repo.list() == [copy]  # Listed copies match

    assert loan_repo.get("l-1") == loan  # Found saved loan
    assert loan_repo.get("missing-loan") is None  # Unknown loan returns None
    assert loan_repo.list() == [loan]  # Listed loans match


def test_checkout_success(library_setup) -> None:  # Happy path: checkout updates copy and loan
    service, _, copy_repo, loan_repo, sample_book = library_setup  # Unpack test setup
    checkout_day = date(2026, 12, 4)  # Fixed start date for predictable due date

    loan = service.checkout(  # Borrow one copy
        sample_book.isbn, "Alice", today=checkout_day  # ISBN, borrower, fixed date
    )

    assert loan.borrower_name == "Alice"  # Borrower saved properly
    assert loan.returned is False  # Loan starts open
    assert loan.due_date == checkout_day + timedelta(days=LOAN_DURATION_DAYS)  # Due in 14 days
    assert loan.copy.is_available is False  # Copy marked unavailable on object
    assert copy_repo.get(loan.copy.copy_id).is_available is False  # Copy marked unavailable in store
    assert loan_repo.get(loan.loan_id) == loan  # Loan saved in store


def test_checkout_default_today_uses_14_days(library_setup) -> None:  # Check default date is today + 14d
    service, _, _, _, sample_book = library_setup  # Unpack setup
    expected_due = date.today() + timedelta(days=14)  # Expected due date from today

    loan = service.checkout(sample_book.isbn, "Bob")  # Checkout without passing today

    assert loan.due_date == expected_due  # Matches 14 days from today


def test_checkout_no_copies_available_raises(library_setup) -> None:  # Error path: 3rd borrower fails
    service, _, _, _, sample_book = library_setup  # Setup has 2 copies

    service.checkout(sample_book.isbn, "Alice")  # Takes copy 1
    service.checkout(sample_book.isbn, "Bob")  # Takes copy 2

    with pytest.raises(NoCopyAvailableError):  # Expect custom error when none left
        service.checkout(sample_book.isbn, "Charlie")  # 3rd checkout should fail


def test_checkout_unknown_isbn_raises(library_setup) -> None:  # Error path: ISBN doesn't exist
    service, _, _, _, _ = library_setup  # Unpack service

    with pytest.raises(NoCopyAvailableError):  # No matching copies exist
        service.checkout("000-0000000000", "Alice")  # Fake ISBN


def test_checkout_empty_borrower_raises(library_setup) -> None:  # Error path: blank name rejected
    service, _, _, _, sample_book = library_setup  # Unpack setup

    with pytest.raises(ValueError):  # Expect ValueError for blank borrower name
        service.checkout(sample_book.isbn, "   ")  # Spaces only


def test_return_copy_success(library_setup) -> None:  # Happy path: return closes loan and frees copy
    service, _, copy_repo, loan_repo, sample_book = library_setup  # Unpack setup
    loan = service.checkout(sample_book.isbn, "Alice")  # Borrow a copy first
    checked_out_copy_id = loan.copy.copy_id  # Remember which copy ID was borrowed

    returned_loan = service.return_copy(loan.loan_id)  # Return it

    assert returned_loan.returned is True  # Loan marked returned
    assert returned_loan.copy.is_available is True  # Copy marked free again
    assert loan_repo.get(loan.loan_id).returned is True  # Saved in loan store as returned
    assert copy_repo.get(checked_out_copy_id).is_available is True  # Saved in copy store as free


def test_return_copy_allows_recheckout(library_setup) -> None:  # Returned copy can be lent out again
    service, _, _, _, sample_book = library_setup  # Setup has 2 copies
    loan_1 = service.checkout(sample_book.isbn, "Alice")  # Borrow copy A
    service.checkout(sample_book.isbn, "Bob")  # Borrow copy B (now 0 free)

    service.return_copy(loan_1.loan_id)  # Return copy A
    loan_3 = service.checkout(sample_book.isbn, "Charlie")  # Charlie should get copy A back

    assert loan_3.copy.copy_id == loan_1.copy.copy_id  # Same copy reused
    assert loan_3.copy.is_available is False  # Unavailable again once lent to Charlie


def test_return_copy_bad_id_raises(library_setup) -> None:  # Error path: unknown loan ID
    service, _, _, _, _ = library_setup  # Unpack service

    with pytest.raises(LoanNotFoundError):  # Expect LoanNotFoundError
        service.return_copy("nonexistent-loan-id")  # Bogus ID


def test_return_copy_already_returned_raises(library_setup) -> None:  # Error path: returning twice fails
    service, _, _, _, sample_book = library_setup  # Unpack setup
    loan = service.checkout(sample_book.isbn, "Alice")  # Borrow copy
    service.return_copy(loan.loan_id)  # First return succeeds

    with pytest.raises(LoanAlreadyReturnedError):  # Second return raises custom error
        service.return_copy(loan.loan_id)  # Duplicate return


def test_list_overdue_with_fixed_today(library_setup) -> None:  # Check overdue filtering on a fixed date
    service, _, _, _, sample_book = library_setup  # Unpack setup

    overdue_loan = service.checkout(  # Borrowed Nov 1 -> due Nov 15
        sample_book.isbn, "Alice", today=date(2026, 11, 1)  # Past due by Nov 24
    )
    returned_old_loan = service.checkout(  # Borrowed Nov 1 -> due Nov 15, but returned
        sample_book.isbn, "Bob", today=date(2026, 11, 1)  # Shouldn't count since returned
    )
    service.return_copy(returned_old_loan.loan_id)  # Mark Bob's loan returned

    due_today_loan = service.checkout(  # Borrowed Nov 10 -> due Nov 24
        sample_book.isbn, "Charlie", today=date(2026, 11, 10)  # Due on fake_today, not overdue yet
    )

    fake_today = date(2026, 11, 24)  # Pretend today is Nov 24, 2026
    overdue = service.list_overdue(today=fake_today)  # Get overdue loans

    assert overdue == [overdue_loan]  # Only Alice's unreturned past-due loan is overdue
    assert due_today_loan not in overdue  # Due today is not late yet
    assert returned_old_loan not in overdue  # Already-returned loan is excluded


def test_list_overdue_empty_when_all_on_time(library_setup) -> None:  # No overdue loans returns []
    service, _, _, _, sample_book = library_setup  # Unpack setup
    service.checkout(sample_book.isbn, "Alice", today=date(2026, 12, 1))  # Due Dec 15

    assert service.list_overdue(today=date(2026, 12, 5)) == []  # Still on time on Dec 5


def test_list_books_get_loan_and_copy_counts(library_setup) -> None:  # Verify service read helpers
    service, _, _, _, sample_book = library_setup
    loan = service.checkout(sample_book.isbn, "Alice")

    # Confirm catalog listing, single-loan lookup, and availability counts match the checkout.
    assert service.list_books() == [sample_book]
    assert service.get_loan(loan.loan_id) == loan
    assert service.get_copy_counts() == {sample_book.isbn: (2, 1)}

    # Looking up a loan ID that was never created should raise LoanNotFoundError.
    with pytest.raises(LoanNotFoundError):
        service.get_loan("missing-loan")


def test_search_books_ranking_tiers() -> None:  # Verify +10 exact title > +5 partial title > +3 author
    book_repo = BookRepository()
    copy_repo = CopyRepository()
    loan_repo = LoanRepository()

    # Add books in reverse score order so the returned order proves sorting actually works.
    unrelated = Book(title="Cooking Basics", author="Jane Doe", isbn="isbn-0")
    author_only = Book(title="Algorithms Unlocked", author="Martin Fowler", isbn="isbn-3")  # +3
    partial_title = Book(title="Martin's Testing Guide", author="Alice Smith", isbn="isbn-5")  # +5
    partial_and_author = Book(title="Martin on Design", author="Robert Martin", isbn="isbn-8")  # +8
    exact_title = Book(title="Martin", author="Bob Jones", isbn="isbn-10")  # +10
    exact_and_author = Book(title="Martin", author="Martin Vance", isbn="isbn-13")  # +13

    for book in [unrelated, author_only, partial_title, partial_and_author, exact_title, exact_and_author]:
        book_repo.add(book)

    # Search for "Martin" and check that highest-scoring matches come out first and non-matches drop out.
    service = LibraryService(book_repo=book_repo, copy_repo=copy_repo, loan_repo=loan_repo)
    results = service.search_books("Martin")

    assert results == [
        exact_and_author,
        exact_title,
        partial_and_author,
        partial_title,
        author_only,
    ]
    assert unrelated not in results


def test_search_books_case_insensitive_and_blank() -> None:  # Case-insensitive + blank query handling
    book_repo = BookRepository()
    book = Book(title="Python", author="Guido van Rossum", isbn="isbn-py")
    book_repo.add(book)
    service = LibraryService(book_repo=book_repo, copy_repo=CopyRepository(), loan_repo=LoanRepository())

    # Different letter casings should still match, while blank queries should return an empty list.
    assert service.search_books("PYTHON") == [book]
    assert service.search_books("PyThOn") == [book]
    assert service.search_books("") == []
    assert service.search_books("   ") == []


def test_search_books_caps_results_at_top_10() -> None:  # Verify top-10 cap keeps highest-scoring matches
    book_repo = BookRepository()
    # Add 12 partial title matches (+5) before 1 exact title match (+10) to confirm sorting happens before slicing.
    for i in range(12):
        book_repo.add(Book(title=f"Python Guide {i}", author="Someone", isbn=f"isbn-{i}"))
    exact = Book(title="Python", author="Anyone", isbn="isbn-exact")
    book_repo.add(exact)

    service = LibraryService(book_repo=book_repo, copy_repo=CopyRepository(), loan_repo=LoanRepository())
    results = service.search_books("Python")

    # Only 10 books come back, and the exact match added last still wins #1 spot.
    assert len(results) == 10
    assert results[0] == exact