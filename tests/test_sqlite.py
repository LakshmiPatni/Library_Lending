"""Integration tests against a real temporary SQLite file (no mocks).

Each test gets its own temp file, which is deleted after the test.
"""

import os
import sqlite3
import tempfile
import threading

import pytest

from library_service import LibraryService
from lru_cache import LRUCache
from models import Book, Copy, NoCopyAvailableError
from sqlite_store import (
    SqliteBookRepository,
    SqliteCopyRepository,
    SqliteDatabase,
    SqliteLoanRepository,
)

ISBN = "978-0000000001"


# --- Fixtures ---


@pytest.fixture
def temp_db_path():
    """Create a temp SQLite file and delete it (plus any journal) after the test."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    yield path
    for leftover in (path, path + "-journal"):
        if os.path.exists(leftover):
            os.remove(leftover)


@pytest.fixture
def open_db(temp_db_path):
    """Open SQLite connections on the temp file; close them all before the file is deleted."""
    opened: list[SqliteDatabase] = []

    def _open() -> SqliteDatabase:
        db = SqliteDatabase(temp_db_path)
        opened.append(db)
        return db

    yield _open
    for db in opened:
        db.close()


def make_service(db: SqliteDatabase, cache: LRUCache | None = None) -> LibraryService:
    return LibraryService(
        book_repo=SqliteBookRepository(db),
        copy_repo=SqliteCopyRepository(db),
        loan_repo=SqliteLoanRepository(db),
        search_cache=cache,
    )


def seed_book(db: SqliteDatabase, isbn: str, copies: int = 1, title: str = "Test Book", author: str = "Ann Author") -> None:
    book = Book(title=title, author=author, isbn=isbn)
    SqliteBookRepository(db).add(book)
    copy_repo = SqliteCopyRepository(db)
    for i in range(copies):
        copy_repo.add(Copy(copy_id=f"{isbn}-c{i + 1}", book=book))


# --- Persistence and lending flow ---


def test_sold_out_end_to_end_through_service(open_db) -> None:
    """Last copy checked out, a second attempt fails cleanly, and a return makes it available again."""
    db = open_db()
    seed_book(db, ISBN, copies=1)
    service = make_service(db)

    loan = service.checkout(ISBN, "Alice")
    assert loan.returned is False
    assert loan.copy.is_available is False

    with pytest.raises(NoCopyAvailableError):
        service.checkout(ISBN, "Bob")

    service.return_copy(loan.loan_id)
    second = service.checkout(ISBN, "Bob")
    assert second.borrower_name == "Bob"


def test_loans_persist_across_connections(open_db) -> None:
    """A loan written through one connection is readable from a new connection."""
    db1 = open_db()
    seed_book(db1, ISBN, copies=1)
    loan = make_service(db1).checkout(ISBN, "Carol")

    db2 = open_db()
    reloaded = make_service(db2).get_loan(loan.loan_id)
    assert reloaded.borrower_name == "Carol"
    assert reloaded.copy.book.isbn == ISBN
    assert reloaded.due_date == loan.due_date
    assert reloaded.copy.is_available is False


def test_database_rejects_second_active_loan_for_same_copy(open_db) -> None:
    """The partial unique index is a backstop: two unreturned loans on one copy are refused."""
    db = open_db()
    seed_book(db, ISBN, copies=1)
    service = make_service(db)
    loan = service.checkout(ISBN, "Dave")

    from models import Loan

    duplicate = Loan(
        loan_id="loan-duplicate",
        copy=loan.copy,
        borrower_name="Eve",
        due_date=loan.due_date,
        returned=False,
    )
    with pytest.raises(sqlite3.IntegrityError):
        SqliteLoanRepository(db).add(duplicate)


# --- Race condition: two checkouts for the last copy ---


def test_concurrent_checkouts_for_last_copy_only_one_succeeds(open_db, temp_db_path) -> None:
    """Two near-simultaneous checkouts for one remaining copy: exactly one wins.

    Each thread uses its own connection to the same file, the way two separate
    processes would. The test repeats the race several times, each with a fresh
    single-copy ISBN.
    """
    rounds = 10
    setup_db = open_db()
    for round_no in range(rounds):
        seed_book(setup_db, f"978-900000000{round_no}", copies=1)

    for round_no in range(rounds):
        isbn = f"978-900000000{round_no}"
        connections = [SqliteDatabase(temp_db_path) for _ in range(2)]
        barrier = threading.Barrier(2)
        outcomes: list[tuple[str, object]] = []
        outcomes_lock = threading.Lock()

        def attempt(db: SqliteDatabase, borrower: str) -> None:
            service = make_service(db)
            barrier.wait()  # Release both threads at the same moment
            try:
                result = ("ok", service.checkout(isbn, borrower))
            except NoCopyAvailableError as exc:
                result = ("sold_out", exc)
            except Exception as exc:  # Anything else is a bug and must fail the test
                result = ("error", exc)
            with outcomes_lock:
                outcomes.append(result)

        threads = [
            threading.Thread(target=attempt, args=(connections[i], f"Borrower {i}"))
            for i in range(2)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        for conn in connections:
            conn.close()

        kinds = sorted(kind for kind, _ in outcomes)
        assert kinds == ["ok", "sold_out"], f"round {round_no}: got {kinds}"

    # Final check: every ISBN ended with exactly one active loan.
    for round_no in range(rounds):
        row = setup_db.fetchone(
            "SELECT COUNT(*) AS n FROM loans AS l JOIN copies AS c ON c.copy_id = l.copy_id "
            "WHERE c.isbn = ? AND l.returned = 0",
            (f"978-900000000{round_no}",),
        )
        assert row["n"] == 1


# --- Search cache against a real database ---


def test_repeated_search_skips_database_when_cached(open_db) -> None:
    """The second identical search is answered from the cache, with no SQL sent to SQLite."""
    db = open_db()
    seed_book(db, "978-1111111111", title="Clean Code", author="Robert C. Martin")
    seed_book(db, "978-2222222222", title="Clean Architecture", author="Robert C. Martin")
    cache = LRUCache(max_size=10)
    service = make_service(db, cache=cache)

    first = service.search_books("Clean")
    queries_after_first = db.query_count

    second = service.search_books("  CLEAN ")  # Normalizes to the same cache key
    queries_after_second = db.query_count

    assert [b.isbn for b in first] == [b.isbn for b in second]
    assert queries_after_first > 0
    assert queries_after_second == queries_after_first  # No new DB statement on the cached call
    assert cache.stats()["hits"] == 1
    assert cache.stats()["misses"] == 1


def test_checkout_invalidates_cached_search_against_database(open_db) -> None:
    """After a checkout, the next search goes back to the database instead of serving stale results."""
    db = open_db()
    seed_book(db, ISBN, copies=1, title="Clean Code", author="Robert C. Martin")
    cache = LRUCache(max_size=10)
    service = make_service(db, cache=cache)

    service.search_books("clean")
    before = db.query_count
    service.checkout(ISBN, "Frank")
    service.search_books("clean")
    assert db.query_count > before + 1  # The checkout and a fresh search both hit the database
    assert cache.stats()["misses"] == 2


# --- Config flag: same service code, different storage ---


def test_env_flag_switches_storage_without_service_changes(temp_db_path, monkeypatch) -> None:
    """Setting LIBRARY_DB_PATH makes the app use SQLite; LibraryService itself is unchanged."""
    import main

    monkeypatch.setenv(main.DB_PATH_ENV_VAR, temp_db_path)
    service = main._build_service()  # Seeds the new SQLite file on first run
    try:
        loan = service.checkout("978-0132350884", "Grace")
        assert loan.borrower_name == "Grace"
        assert os.path.exists(temp_db_path)
    finally:
        service._loan_repo._db.close()  # Release the file so Windows can delete it
