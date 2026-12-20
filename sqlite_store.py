"""SQLite-backed repositories with the same interface as the in-memory store.

LibraryService works with either set of repositories. Only the constructor
changes when you switch storage.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from threading import RLock
from typing import Iterator

from models import Book, Copy, Loan

# Startup table definitions: books hold catalog info, copies track physical shelves,
# and loans record who borrowed which copy. Safe to re-run every time the app boots.
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS books (
    isbn   TEXT PRIMARY KEY,
    title  TEXT NOT NULL,
    author TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS copies (
    copy_id      TEXT PRIMARY KEY,
    isbn         TEXT NOT NULL REFERENCES books(isbn),
    is_available INTEGER NOT NULL DEFAULT 1 CHECK (is_available IN (0, 1))
);

CREATE TABLE IF NOT EXISTS loans (
    loan_id       TEXT PRIMARY KEY,
    copy_id       TEXT NOT NULL REFERENCES copies(copy_id),
    borrower_name TEXT NOT NULL,
    due_date      TEXT NOT NULL,            -- ISO-8601 date, e.g. 2026-01-31
    returned      INTEGER NOT NULL DEFAULT 0 CHECK (returned IN (0, 1))
);

CREATE INDEX IF NOT EXISTS idx_copies_isbn ON copies(isbn);

-- Database-level safety net: only one unreturned loan can point to a copy at any time.
-- Even if two requests somehow slipped past app logic, SQLite rejects the second insert.
CREATE UNIQUE INDEX IF NOT EXISTS one_active_loan_per_copy
    ON loans(copy_id) WHERE returned = 0;
"""


class SqliteDatabase:
    """Owns one SQLite connection and serializes access to it."""

    def __init__(self, path: str | Path, busy_timeout_s: float = 10.0) -> None:
        self.path = str(path)
        # Re-entrant lock lets helper methods call each other on the same thread without deadlocking.
        self._lock = RLock()
        self.query_count = 0  # Tracks how many SQL calls ran (used by cache tests)

        # Open SQLite with explicit transaction control so we can run BEGIN IMMEDIATE ourselves.
        self._conn = sqlite3.connect(
            self.path,
            timeout=busy_timeout_s,
            check_same_thread=False,
            isolation_level=None,
        )
        # Row factory lets us read columns by name (row["title"]) instead of tuple index.
        self._conn.row_factory = sqlite3.Row

        # Enforce foreign keys and create tables/indexes on startup if they don't exist yet.
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(SCHEMA_SQL)

    def fetchall(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        # Run a SELECT that returns multiple rows while holding the connection lock.
        with self._lock:
            self.query_count += 1
            return self._conn.execute(sql, params).fetchall()

    def fetchone(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        # Run a SELECT that returns a single row (or None) while holding the lock.
        with self._lock:
            self.query_count += 1
            return self._conn.execute(sql, params).fetchone()

    def execute(self, sql: str, params: tuple = ()) -> None:
        # Run a single write statement (INSERT/UPDATE) safely under the lock.
        with self._lock:
            self.query_count += 1
            self._conn.execute(sql, params)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Run a block inside BEGIN IMMEDIATE ... COMMIT, rolling back on any error."""
        # BEGIN IMMEDIATE grabs SQLite's write lock upfront so no other writer can jump
        # in between reading a copy's availability and marking it checked out.
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                # If anything fails inside the block, undo everything cleanly.
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def close(self) -> None:
        # Close the database connection cleanly (important on Windows before deleting temp files).
        with self._lock:
            self._conn.close()


class SqliteBookRepository:
    """Stores and reads Book records in the SQLite books table."""

    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    def add(self, book: Book) -> None:
        # Insert a new book, or update its title/author if that ISBN already exists.
        self._db.execute(
            """
            INSERT INTO books (isbn, title, author) VALUES (?, ?, ?)
            ON CONFLICT(isbn) DO UPDATE SET title = excluded.title, author = excluded.author
            """,
            (book.isbn, book.title, book.author),
        )

    def get(self, isbn: str) -> Book | None:
        # Look up one book by ISBN and convert the row back into a Book object.
        row = self._db.fetchone("SELECT isbn, title, author FROM books WHERE isbn = ?", (isbn,))
        return _row_to_book(row) if row else None

    def list(self) -> list[Book]:
        # Fetch every book in insertion order so catalog listings stay predictable.
        rows = self._db.fetchall("SELECT isbn, title, author FROM books ORDER BY rowid")
        return [_row_to_book(row) for row in rows]


class SqliteCopyRepository:
    """Stores physical copies and handles atomic copy claiming during checkout."""

    _SELECT_COPY = """
        SELECT c.copy_id, c.is_available, b.isbn, b.title, b.author
        FROM copies AS c JOIN books AS b ON b.isbn = c.isbn
    """

    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    def add(self, copy: Copy) -> None:
        # Ensure the parent book row exists first (for foreign key safety), then insert
        # or update this physical copy's availability.
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO books (isbn, title, author) VALUES (?, ?, ?) "
                "ON CONFLICT(isbn) DO NOTHING",
                (copy.book.isbn, copy.book.title, copy.book.author),
            )
            conn.execute(
                """
                INSERT INTO copies (copy_id, isbn, is_available) VALUES (?, ?, ?)
                ON CONFLICT(copy_id) DO UPDATE SET is_available = excluded.is_available
                """,
                (copy.copy_id, copy.book.isbn, int(copy.is_available)),
            )

    def get(self, copy_id: str) -> Copy | None:
        # Fetch a single copy joined with its Book details.
        row = self._db.fetchone(f"{self._SELECT_COPY} WHERE c.copy_id = ?", (copy_id,))
        return _row_to_copy(row) if row else None

    def list(self) -> list[Copy]:
        # Return every physical copy across all books.
        rows = self._db.fetchall(f"{self._SELECT_COPY} ORDER BY c.rowid")
        return [_row_to_copy(row) for row in rows]

    def claim_available_copy(self, isbn: str) -> Copy | None:
        """Atomically find a free copy for the ISBN and mark it taken."""
        # Everything runs inside one BEGIN IMMEDIATE transaction: pick the first free copy,
        # flip it to unavailable (double-checking is_available = 1 in the WHERE clause),
        # and return the updated Copy so two simultaneous callers can never claim the same one.
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT copy_id FROM copies WHERE isbn = ? AND is_available = 1 "
                "ORDER BY copy_id LIMIT 1",
                (isbn,),
            ).fetchone()
            if row is None:
                return None

            updated = conn.execute(
                "UPDATE copies SET is_available = 0 WHERE copy_id = ? AND is_available = 1",
                (row["copy_id"],),
            ).rowcount
            if updated != 1:
                return None

            claimed = conn.execute(
                f"{self._SELECT_COPY} WHERE c.copy_id = ?", (row["copy_id"],)
            ).fetchone()
            return _row_to_copy(claimed)


class SqliteLoanRepository:
    """Stores and reads Loan records joined with their copy and book metadata."""

    _SELECT_LOAN = """
        SELECT l.loan_id, l.borrower_name, l.due_date, l.returned,
               c.copy_id, c.is_available, b.isbn, b.title, b.author
        FROM loans AS l
        JOIN copies AS c ON c.copy_id = l.copy_id
        JOIN books AS b ON b.isbn = c.isbn
    """

    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    def add(self, loan: Loan) -> None:
        # Save a new loan, or flip returned=1 when an existing loan is returned.
        # If a duplicate unreturned loan were tried for the same copy, the unique index blocks it.
        self._db.execute(
            """
            INSERT INTO loans (loan_id, copy_id, borrower_name, due_date, returned)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(loan_id) DO UPDATE SET returned = excluded.returned
            """,
            (
                loan.loan_id,
                loan.copy.copy_id,
                loan.borrower_name,
                loan.due_date.isoformat(),
                int(loan.returned),
            ),
        )

    def get(self, loan_id: str) -> Loan | None:
        # Look up a single loan along with its copy and book info.
        row = self._db.fetchone(f"{self._SELECT_LOAN} WHERE l.loan_id = ?", (loan_id,))
        return _row_to_loan(row) if row else None

    def list(self) -> list[Loan]:
        # Return all loans in chronological creation order.
        rows = self._db.fetchall(f"{self._SELECT_LOAN} ORDER BY l.rowid")
        return [_row_to_loan(row) for row in rows]


# --- Helpers that turn SQLite rows back into our Python dataclasses ---


def _row_to_book(row: sqlite3.Row) -> Book:
    return Book(title=row["title"], author=row["author"], isbn=row["isbn"])


def _row_to_copy(row: sqlite3.Row) -> Copy:
    book = Book(title=row["title"], author=row["author"], isbn=row["isbn"])
    return Copy(copy_id=row["copy_id"], book=book, is_available=bool(row["is_available"]))


def _row_to_loan(row: sqlite3.Row) -> Loan:
    book = Book(title=row["title"], author=row["author"], isbn=row["isbn"])
    copy = Copy(copy_id=row["copy_id"], book=book, is_available=bool(row["is_available"]))
    return Loan(
        loan_id=row["loan_id"],
        copy=copy,
        borrower_name=row["borrower_name"],
        due_date=date.fromisoformat(row["due_date"]),
        returned=bool(row["returned"]),
    )
