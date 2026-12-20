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


# --- Fixtures & Test Helpers ---


@pytest.fixture
def temp_db_path():
    """Create a temp SQLite file and delete it (plus any journal) after the test."""
    # Reserve a unique temporary file path, close the handle immediately so SQLite can open it,
    # and clean up both the .db file and its rollback journal when the test finishes.
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    yield path
    for leftover in (path, path + "-journal"):
        if os.path.exists(leftover):
            os.remove(leftover)


@pytest.fixture
def open_db(temp_db_path):
    """Open SQLite connections on the temp file; close them all before the file is deleted."""
    # Track every connection opened during a test so Windows releases all file locks before cleanup.
    opened: list[SqliteDatabase] = []

    def _open() -> SqliteDatabase:
        db = SqliteDatabase(temp_db_path)
        opened.append(db)
        return db

    yield _open
    for db in opened:
        db.close()


def make_service(db: SqliteDatabase, cache: LRUCache | None = None) -> LibraryService:
    """Wire a LibraryService directly to the SQLite repositories."""
    return LibraryService(
        book_repo=SqliteBookRepository(db),
        copy_repo=SqliteCopyRepository(db),
        loan_repo=SqliteLoanRepository(db),
        search_cache=cache,
    )


def seed_book(db: SqliteDatabase, isbn: str, copies: int = 1, title: str = "Test Book", author: str = "Ann Author") -> None:
    """Insert one book and its physical copies into the test SQLite database."""
    book = Book(title=title, author=author, isbn=isbn)
    SqliteBookRepository(db).add(book)
    copy_repo = SqliteCopyRepository(db)
    for i in range(copies):
        copy_repo.add(Copy(copy_id=f"{isbn}-c{i + 1}", book=book))


# --- Persistence & End-to-End Lending Tests ---


def test_sold_out_end_to_end_through_service(open_db) -> None:
    """Last copy checked out, a second attempt fails cleanly, and a return makes it available again."""
    # Seed 1 copy on disk, check it out, verify a second checkout raises NoCopyAvailableError,
    # then return it and confirm someone else can check it out.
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
    # Write a checkout on connection 1, then open a brand new connection 2 to prove data lives on disk.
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
    # Bypass LibraryService and try inserting a second unreturned loan straight into SQLite:
    # the partial unique index (one_active_loan_per_copy) must raise IntegrityError.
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


# --- Concurrency Race Condition Test ---


def test_concurrent_checkouts_for_last_copy_only_one_succeeds(open_db, temp_db_path) -> None:
    """Two near-simultaneous checkouts for one remaining copy: exactly one wins."""
    # Create 10 single-copy books so we can run the race 10 times.
    rounds = 10
    setup_db = open_db()
    for round_no in range(rounds):
        seed_book(setup_db, f"978-900000000{round_no}", copies=1)

    for round_no in range(rounds):
        isbn = f"978-900000000{round_no}"
        # Give each thread its own SQLite connection and synchronize them with a Barrier
        # so both hit checkout() at the exact same instant.
        connections = [SqliteDatabase(temp_db_path) for _ in range(2)]
        barrier = threading.Barrier(2)
        outcomes: list[tuple[str, object]] = []
        outcomes_lock = threading.Lock()

        def attempt(db: SqliteDatabase, borrower: str) -> None:
            service = make_service(db)
            barrier.wait()
            try:
                result = ("ok", service.checkout(isbn, borrower))
            except NoCopyAvailableError as exc:
                result = ("sold_out", exc)
            except Exception as exc:
                result = ("error", exc)
            with outcomes_lock:
                outcomes.append(result)

        # Start both threads, wait for them to finish, and close their connections.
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

        # Every single round must produce exactly one winner ("ok") and one loser ("sold_out").
        kinds = sorted(kind for kind, _ in outcomes)
        assert kinds == ["ok", "sold_out"], f"round {round_no}: got {kinds}"

    # Double-check the database itself: only 1 active loan row exists per single-copy book.
    for round_no in range(rounds):
        row = setup_db.fetchone(
            "SELECT COUNT(*) AS n FROM loans AS l JOIN copies AS c ON c.copy_id = l.copy_id "
            "WHERE c.isbn = ? AND l.returned = 0",
            (f"978-900000000{round_no}",),
        )
        assert row["n"] == 1


# --- Search Cache Integration Tests Against Real SQLite ---


def test_repeated_search_skips_database_when_cached(open_db) -> None:
    """The second identical search is answered from the cache, with no SQL sent to SQLite."""
    # Run a search, record db.query_count, then repeat the search (different case/spacing)
    # and verify query_count did not go up at all.
    db = open_db()
    seed_book(db, "978-1111111111", title="Clean Code", author="Robert C. Martin")
    seed_book(db, "978-2222222222", title="Clean Architecture", author="Robert C. Martin")
    cache = LRUCache(max_size=10)
    service = make_service(db, cache=cache)

    first = service.search_books("Clean")
    queries_after_first = db.query_count

    second = service.search_books("  CLEAN ")
    queries_after_second = db.query_count

    assert [b.isbn for b in first] == [b.isbn for b in second]
    assert queries_after_first > 0
    assert queries_after_second == queries_after_first
    assert cache.stats()["hits"] == 1
    assert cache.stats()["misses"] == 1


def test_checkout_invalidates_cached_search_against_database(open_db) -> None:
    """After a checkout, the next search goes back to the database instead of serving stale results."""
    # Seed the cache with a search, check out a book (invalidating cache), then search again
    # and confirm SQLite is queried again (misses increases to 2).
    db = open_db()
    seed_book(db, ISBN, copies=1, title="Clean Code", author="Robert C. Martin")
    cache = LRUCache(max_size=10)
    service = make_service(db, cache=cache)

    service.search_books("clean")
    before = db.query_count
    service.checkout(ISBN, "Frank")
    service.search_books("clean")
    assert db.query_count > before + 1
    assert cache.stats()["misses"] == 2


# --- Config Flag Switch Test ---


def test_env_flag_switches_storage_without_service_changes(temp_db_path, monkeypatch) -> None:
    """Setting LIBRARY_DB_PATH makes the app use SQLite; LibraryService itself is unchanged."""
    # Point LIBRARY_DB_PATH to our temp file, build the service via main._build_service(),
    # and confirm checkout writes to the SQLite file on disk.
    import main

    monkeypatch.setenv(main.DB_PATH_ENV_VAR, temp_db_path)
    service = main._build_service()
    try:
        loan = service.checkout("978-0132350884", "Grace")
        assert loan.borrower_name == "Grace"
        assert os.path.exists(temp_db_path)
    finally:
        # Close the SQLite connection so Windows can delete the temp file cleanly.
        service._loan_repo._db.close()
