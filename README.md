# Library Lending Service

Core domain model, in-memory repositories, business logic layer, and a FastAPI REST API for a library lending service in Python.

## Module Layout

- `models.py` — Domain dataclasses and domain exceptions:
  - `Book(title, author, isbn)`: Catalog metadata for a book.
  - `Copy(copy_id, book, is_available=True)`: Physical copy of a book that can be checked out.
  - `Loan(loan_id, copy, borrower_name, due_date, returned=False)`: Tracks an active or returned loan.
  - `NoCopyAvailableError`, `LoanNotFoundError`, `LoanAlreadyReturnedError`: Domain error classes.
- `store.py` — In-memory dictionary-backed repositories (`BookRepository`, `CopyRepository`, `LoanRepository`), each exposing `add`, `get`, and `list` without any business rules.
- `library_service.py` — Service layer (`LibraryService`) implementing lending rules and catalog queries (`checkout`, `return_copy`, `list_overdue`, `list_books`, `get_loan`, `get_copy_counts`, `search_books`) against the `Repository` protocol.
- `seed.py` — Catalog seeding helper with 20+ varied books (multiple copies, overlapping titles/authors for ranking tests).
- `main.py` — FastAPI application exposing REST endpoints and a lightweight HTML/JS dashboard.
- `test_library.py` — `pytest` unit tests covering the domain/service layer (Week 1).
- `tests/test_api.py` — `pytest` API-level tests using `TestClient` (Week 2).
- `sqlite_store.py` — SQLite repositories (`SqliteBookRepository`, `SqliteCopyRepository`, `SqliteLoanRepository`) with the same interface as the in-memory ones, plus the schema and the `BEGIN IMMEDIATE` transaction helper.
- `lru_cache.py` — Thread-safe `LRUCache` (dict + `OrderedDict`) with hit/miss counters.
- `tests/test_sqlite.py` — Integration tests on real temporary SQLite files, including the concurrent-checkout race test.
- `tests/test_cache.py` — Cache unit tests, service caching tests, and the `GET /stats` test.
- `static/index.html` — Single-page dashboard UI served at `GET /`.

## Running the Server

Install dependencies:

```bash
pip install -r requirements.txt
```

Start the development server with auto-reload:

```bash
uvicorn main:app --reload
```

The API will be available at `http://localhost:8000`.
The dashboard UI is served at `http://localhost:8000/`.
Interactive API docs (Swagger UI) at `http://localhost:8000/docs`.

## Running the Tests

Run all tests verbosely:

```bash
python -m pytest -v
```

Run only unit tests (Week 1):

```bash
python -m pytest test_library.py -v
```

Run only API tests (Week 2):

```bash
python -m pytest tests/test_api.py -v
```

## API Endpoints

### Checkout a Book
```bash
curl -X POST http://localhost:8000/checkout \
  -H "Content-Type: application/json" \
  -d '{"isbn": "978-0132350884", "borrower_name": "Alice"}'
```
**Success (200):** Returns loan details with `loan_id`, `copy_id`, `due_date`, etc.
**Errors:**
- `409` — No copy available for the ISBN (or ISBN not found)
- `400` — Borrower name is empty/blank

### Return a Book
```bash
curl -X POST http://localhost:8000/return/loan-a1b2c3d4
```
**Success (200):** Returns updated loan with `returned: true`.
**Errors:**
- `404` — Loan ID not found
- `409` — Loan already returned

### List All Books (with pagination)
```bash
curl "http://localhost:8000/books?page=1&page_size=10"
```
**Success (200):** Returns array of books with `isbn`, `title`, `author`, `total_copies`, `available_copies`.

### Get Loan Details
```bash
curl http://localhost:8000/loans/loan-a1b2c3d4
```
**Success (200):** Returns loan details.
**Errors:**
- `404` — Loan not found

### Search Books (Relevance Ranked)
```bash
curl "http://localhost:8000/books/search?q=Clean Code"
```
**Success (200):** Returns `{ "query": "...", "results": [...] }` with up to 10 books ranked by:
1. **Exact title match** (+10 points)
2. **Partial title match** (+5 points)
3. **Author match** (+3 points)

Results are sorted by score descending.

## Search Ranking Examples

With the seeded catalog, try these searches:

| Query | Expected Top Results |
|-------|---------------------|
| `Clean Code` | 1. "Clean Code" (exact title, +10) |
| `Clean` | "Clean Code", "Clean Architecture", "The Clean Coder", "Clean Agile" (all partial title, +5) |
| `Python` | "Python Crash Course", "Fluent Python", "Effective Python", "Python Cookbook", "Automate the Boring Stuff with Python" (all partial title, +5) |
| `Robert C. Martin` | All 4 books by Robert C. Martin (author match, +3) |
| `Fluent Python` | 1. "Fluent Python" (exact title, +10) |

## Persistence (SQLite)

Storage is chosen by the `LIBRARY_DB_PATH` environment variable:

```powershell
# SQLite file (created and seeded on first run; data survives restarts)
$env:LIBRARY_DB_PATH = "library.db"
uvicorn main:app --reload

# Unset = in-memory (the default, and what the tests use)
Remove-Item Env:LIBRARY_DB_PATH
```

`LibraryService` does not change between the two. Only the repositories are different.

Tables (`sqlite_store.py`, `SCHEMA_SQL`, run on every startup):
- `books(isbn PK, title, author)`
- `copies(copy_id PK, isbn -> books, is_available)`
- `loans(loan_id PK, copy_id -> copies, borrower_name, due_date, returned)`

## Concurrency Safeguard

Two checkouts for the last copy must not both succeed. There are two layers:

1. **Atomic claim.** `copy_repo.claim_available_copy(isbn)` finds a free copy and marks it taken in one step. In SQLite this runs inside `BEGIN IMMEDIATE`, which takes the write lock before the read. In memory it runs under a `Lock`.
2. **Database constraint.** A partial unique index, `one_active_loan_per_copy ON loans(copy_id) WHERE returned = 0`, rejects a second unreturned loan for the same copy even if application code were wrong.

`tests/test_sqlite.py::test_concurrent_checkouts_for_last_copy_only_one_succeeds` starts two threads with separate connections to one file, releases them at the same moment with a barrier, and repeats the race 10 times. Each round must produce exactly one `ok` and one `sold_out`.

If checkout fails after the copy is claimed (for example, the loan insert fails), the copy is released again.

## Search Cache

`search_books()` results are cached in an `LRUCache` (max 128 entries), keyed by the normalized query (trimmed and lowercased). The whole cache is cleared on any checkout or return, so cached results never reflect a stale catalog.

`GET /stats` reports the counters since the server started:

```bash
curl http://localhost:8000/stats
# {"hits": 1, "misses": 1, "size": 1, "max_size": 128, "hit_rate": 0.5}
```

## Architecture Notes

- **Layered separation**: Domain models (`models.py`), repositories (`store.py`), and business logic (`library_service.py`) are completely decoupled from HTTP concerns.
- **Exception mapping**: Custom service exceptions (`NoCopyAvailableError`, `LoanNotFoundError`, `LoanAlreadyReturnedError`) are mapped to HTTP status codes (`409`, `404`, `409`) inside the FastAPI layer only — never inside `LibraryService`.
- **Pluggable storage**: In-memory dictionaries by default, or SQLite when `LIBRARY_DB_PATH` is set. Both implement the same repository interface.
- **Relevance ranking**: `search_books()` implements explicit scoring (exact title > partial title > author) with deterministic sorting.

## Seed Data

The catalog includes 20 books with intentional overlaps:
- **Robert C. Martin**: "Clean Code", "Clean Architecture", "The Clean Coder", "Clean Agile"
- **Python series**: "Python Crash Course", "Fluent Python", "Effective Python", "Python Cookbook", "Automate the Boring Stuff with Python"
- **Classics**: "Design Patterns", "Domain-Driven Design", "Refactoring", "Working Effectively with Legacy Code", "Test Driven Development", "Continuous Delivery", "The Pragmatic Programmer", "Code Complete", "SICP", "Introduction to Algorithms", "Art of Computer Programming"

Multiple copies per book (1–3) allow testing checkout/return flows and availability counts.