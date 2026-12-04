"""Unit tests for the library lending domain models, repositories, and service."""

from datetime import date, timedelta

import pytest

from library_service import LOAN_DURATION_DAYS, LibraryService
from models import (
    Book,
    Copy,
    Loan,
    LoanAlreadyReturnedError,
    LoanNotFoundError,
    NoCopyAvailableError,
)
from store import BookRepository, CopyRepository, LoanRepository


@pytest.fixture
def sample_book() -> Book:
    return Book(
        title="Clean Architecture",
        author="Robert C. Martin",
        isbn="978-0134494166",
    )


@pytest.fixture
def library_setup(sample_book: Book):
    book_repo = BookRepository()
    copy_repo = CopyRepository()
    loan_repo = LoanRepository()

    book_repo.add(sample_book)
    copy_1 = Copy(copy_id="copy-1", book=sample_book, is_available=True)
    copy_2 = Copy(copy_id="copy-2", book=sample_book, is_available=True)
    copy_repo.add(copy_1)
    copy_repo.add(copy_2)

    service = LibraryService(
        book_repo=book_repo,
        copy_repo=copy_repo,
        loan_repo=loan_repo,
    )
    return service, book_repo, copy_repo, loan_repo, sample_book


def test_repositories_add_get_list(sample_book: Book) -> None:
    book_repo = BookRepository()
    copy_repo = CopyRepository()
    loan_repo = LoanRepository()

    book_repo.add(sample_book)
    copy = Copy(copy_id="c-1", book=sample_book)
    copy_repo.add(copy)
    loan = Loan(
        loan_id="l-1",
        copy=copy,
        borrower_name="Alice",
        due_date=date(2026, 12, 18),
    )
    loan_repo.add(loan)

    assert book_repo.get(sample_book.isbn) == sample_book
    assert book_repo.get("missing-isbn") is None
    assert book_repo.list() == [sample_book]

    assert copy_repo.get("c-1") == copy
    assert copy_repo.get("missing-copy") is None
    assert copy_repo.list() == [copy]

    assert loan_repo.get("l-1") == loan
    assert loan_repo.get("missing-loan") is None
    assert loan_repo.list() == [loan]


def test_checkout_success(library_setup) -> None:
    service, _, copy_repo, loan_repo, sample_book = library_setup
    checkout_day = date(2026, 12, 4)

    loan = service.checkout(
        sample_book.isbn, "Alice", today=checkout_day
    )

    assert loan.borrower_name == "Alice"
    assert loan.returned is False
    assert loan.due_date == checkout_day + timedelta(days=LOAN_DURATION_DAYS)
    assert loan.copy.is_available is False
    assert copy_repo.get(loan.copy.copy_id).is_available is False
    assert loan_repo.get(loan.loan_id) == loan


def test_checkout_default_today_uses_14_days(library_setup) -> None:
    service, _, _, _, sample_book = library_setup
    expected_due = date.today() + timedelta(days=14)

    loan = service.checkout(sample_book.isbn, "Bob")

    assert loan.due_date == expected_due


def test_checkout_no_copies_available_raises(library_setup) -> None:
    service, _, _, _, sample_book = library_setup

    service.checkout(sample_book.isbn, "Alice")
    service.checkout(sample_book.isbn, "Bob")

    with pytest.raises(NoCopyAvailableError):
        service.checkout(sample_book.isbn, "Charlie")


def test_checkout_unknown_isbn_raises(library_setup) -> None:
    service, _, _, _, _ = library_setup

    with pytest.raises(NoCopyAvailableError):
        service.checkout("000-0000000000", "Alice")


def test_checkout_empty_borrower_raises(library_setup) -> None:
    service, _, _, _, sample_book = library_setup

    with pytest.raises(ValueError):
        service.checkout(sample_book.isbn, "   ")


def test_return_copy_success(library_setup) -> None:
    service, _, copy_repo, loan_repo, sample_book = library_setup
    loan = service.checkout(sample_book.isbn, "Alice")
    checked_out_copy_id = loan.copy.copy_id

    returned_loan = service.return_copy(loan.loan_id)

    assert returned_loan.returned is True
    assert returned_loan.copy.is_available is True
    assert loan_repo.get(loan.loan_id).returned is True
    assert copy_repo.get(checked_out_copy_id).is_available is True


def test_return_copy_allows_recheckout(library_setup) -> None:
    service, _, _, _, sample_book = library_setup
    loan_1 = service.checkout(sample_book.isbn, "Alice")
    service.checkout(sample_book.isbn, "Bob")

    service.return_copy(loan_1.loan_id)
    loan_3 = service.checkout(sample_book.isbn, "Charlie")

    assert loan_3.copy.copy_id == loan_1.copy.copy_id
    assert loan_3.copy.is_available is False


def test_return_copy_bad_id_raises(library_setup) -> None:
    service, _, _, _, _ = library_setup

    with pytest.raises(LoanNotFoundError):
        service.return_copy("nonexistent-loan-id")


def test_return_copy_already_returned_raises(library_setup) -> None:
    service, _, _, _, sample_book = library_setup
    loan = service.checkout(sample_book.isbn, "Alice")
    service.return_copy(loan.loan_id)

    with pytest.raises(LoanAlreadyReturnedError):
        service.return_copy(loan.loan_id)


def test_list_overdue_with_fixed_today(library_setup) -> None:
    service, _, _, _, sample_book = library_setup

    overdue_loan = service.checkout(
        sample_book.isbn, "Alice", today=date(2026, 11, 1)
    )  # due 2026-11-15
    returned_old_loan = service.checkout(
        sample_book.isbn, "Bob", today=date(2026, 11, 1)
    )  # due 2026-11-15, but returned
    service.return_copy(returned_old_loan.loan_id)

    due_today_loan = service.checkout(
        sample_book.isbn, "Charlie", today=date(2026, 11, 10)
    )  # due 2026-11-24

    fake_today = date(2026, 11, 24)
    overdue = service.list_overdue(today=fake_today)

    assert overdue == [overdue_loan]
    assert due_today_loan not in overdue
    assert returned_old_loan not in overdue


def test_list_overdue_empty_when_all_on_time(library_setup) -> None:
    service, _, _, _, sample_book = library_setup
    service.checkout(sample_book.isbn, "Alice", today=date(2026, 12, 1))

    assert service.list_overdue(today=date(2026, 12, 5)) == []
