# Library Lending Service

Core domain model, in-memory repositories, and business logic layer for a library lending service in Python.

## Module Layout

- `models.py` — Domain dataclasses and domain exceptions:
  - `Book(title, author, isbn)`: Catalog metadata for a book.
  - `Copy(copy_id, book, is_available=True)`: Physical copy of a book that can be checked out.
  - `Loan(loan_id, copy, borrower_name, due_date, returned=False)`: Tracks an active or returned loan.
  - `NoCopyAvailableError`, `LoanNotFoundError`, `LoanAlreadyReturnedError`: Domain error classes.
- `store.py` — In-memory dictionary-backed repositories (`BookRepository`, `CopyRepository`, `LoanRepository`), each exposing `add`, `get`, and `list` without any business rules.
- `library_service.py` — Service layer (`LibraryService`) implementing lending rules (`checkout`, `return_copy`, `list_overdue`) against the `Repository` protocol.
- `test_library.py` — `pytest` unit tests covering happy paths, error paths, and overdue tracking.

## Running the Tests

Run all tests verbosely with `pytest`:

```bash
python -m pytest -v
```

*(If your Python `Scripts` directory is on `PATH`, `pytest -v` works directly.)*
