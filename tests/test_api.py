"""API-level tests for the library lending REST API."""

from fastapi.testclient import TestClient
import pytest

from library_service import LibraryService
from main import app, get_service, initialize_service
from models import Book, Copy
from store import BookRepository, CopyRepository, LoanRepository

# FastAPI's TestClient lets us call endpoints directly in memory without starting uvicorn.
client = TestClient(app)


# --- Fixtures ---


@pytest.fixture(autouse=True)
def reset_service():
    """Reset the shared service state and clear dependency overrides per test."""
    # Give every test a clean seeded library and clear any custom service overrides afterwards.
    app.dependency_overrides.clear()
    initialize_service()
    yield
    app.dependency_overrides.clear()


# --- Checkout Tests ---


def test_checkout_success() -> None:
    """POST /checkout succeeds and returns loan details."""
    # Grab any seeded book that currently has at least one free copy.
    books = client.get("/books").json()
    available_book = next((b for b in books if b["available_copies"] > 0), None)
    assert available_book is not None

    # Check it out and verify both the HTTP response body and our security headers.
    isbn = available_book["isbn"]
    response = client.post("/checkout", json={"isbn": isbn, "borrower_name": "Alice"})
    assert response.status_code == 200
    assert response.headers.get("X-Content-Type-Options") == "nosniff"
    assert response.headers.get("X-Frame-Options") == "DENY"

    loan = response.json()
    assert loan["borrower_name"] == "Alice"
    assert loan["returned"] is False
    assert loan["isbn"] == isbn
    assert "loan_id" in loan
    assert "copy_id" in loan
    assert "due_date" in loan


def test_checkout_zero_copies_returns_409() -> None:
    """POST /checkout with zero available copies returns HTTP 409."""
    # Pick a book with only 1 copy, check it out once, then confirm a second checkout gets 409 Conflict.
    books = client.get("/books").json()
    single_copy_book = next((b for b in books if b["available_copies"] == 1), None)
    assert single_copy_book is not None

    isbn = single_copy_book["isbn"]
    first = client.post("/checkout", json={"isbn": isbn, "borrower_name": "User1"})
    assert first.status_code == 200

    response = client.post("/checkout", json={"isbn": isbn, "borrower_name": "User2"})
    assert response.status_code == 409
    error = response.json()
    assert "detail" in error
    assert "available" in error["detail"].lower() or "no copy" in error["detail"].lower()


def test_checkout_unknown_isbn_returns_409() -> None:
    """POST /checkout with unknown ISBN returns HTTP 409."""
    # Checking out an ISBN that isn't in the library has no copies free -> 409 Conflict.
    response = client.post(
        "/checkout", json={"isbn": "000-0000000000", "borrower_name": "Alice"}
    )
    assert response.status_code == 409
    assert "detail" in response.json()


def test_checkout_empty_borrower_returns_400() -> None:
    """POST /checkout with whitespace-only borrower name returns HTTP 400."""
    # Spaces-only borrower passes Pydantic's min_length=1, then gets caught as 400 Bad Request by the service.
    books = client.get("/books").json()
    isbn = books[0]["isbn"]

    response = client.post("/checkout", json={"isbn": isbn, "borrower_name": "   "})
    assert response.status_code == 400
    assert "detail" in response.json()


# --- Return Tests ---


def test_return_success() -> None:
    """POST /return/{loan_id} succeeds and returns updated loan."""
    # Check out a book first so we have a real loan_id to return.
    books = client.get("/books").json()
    available_book = next((b for b in books if b["available_copies"] > 0), None)
    assert available_book is not None

    checkout_response = client.post(
        "/checkout", json={"isbn": available_book["isbn"], "borrower_name": "Bob"}
    )
    assert checkout_response.status_code == 200
    loan_id = checkout_response.json()["loan_id"]

    # Return it and verify the API marks returned=True.
    response = client.post(f"/return/{loan_id}")
    assert response.status_code == 200

    returned_loan = response.json()
    assert returned_loan["loan_id"] == loan_id
    assert returned_loan["returned"] is True


def test_return_unknown_loan_returns_404() -> None:
    """POST /return/{loan_id} with unknown loan ID returns HTTP 404."""
    # Returning a bogus loan_id should produce a clear 404 Not Found error.
    response = client.post("/return/nonexistent-loan-id")
    assert response.status_code == 404
    error = response.json()
    assert "detail" in error
    assert "not found" in error["detail"].lower()


def test_return_already_returned_returns_409() -> None:
    """POST /return/{loan_id} for already-returned loan returns HTTP 409."""
    # First return should succeed; trying to return the exact same loan twice should get 409 Conflict.
    books = client.get("/books").json()
    available_book = next((b for b in books if b["available_copies"] > 0), None)
    assert available_book is not None

    checkout_response = client.post(
        "/checkout", json={"isbn": available_book["isbn"], "borrower_name": "Charlie"}
    )
    loan_id = checkout_response.json()["loan_id"]

    assert client.post(f"/return/{loan_id}").status_code == 200

    response = client.post(f"/return/{loan_id}")
    assert response.status_code == 409
    error = response.json()
    assert "detail" in error
    assert "already" in error["detail"].lower()


# --- List Books & Pagination Tests ---


def test_list_books_returns_availability() -> None:
    """GET /books returns books with copy availability counts."""
    # Default GET /books returns page 1 (10 books) with total and available copy counts.
    response = client.get("/books")
    assert response.status_code == 200

    books = response.json()
    assert isinstance(books, list)
    assert len(books) == 10

    for book in books:
        assert "isbn" in book
        assert "title" in book
        assert "author" in book
        assert "total_copies" in book
        assert "available_copies" in book
        assert book["total_copies"] >= book["available_copies"]


def test_list_books_default_pagination_boundaries() -> None:
    """GET /books default page_size=10 splits 20 seeded books into 10, 10, and []."""
    # Fetch pages 1, 2, and 3 across the 20 seeded books and verify no overlaps or missing items.
    page1_res = client.get("/books?page=1&page_size=10")
    page2_res = client.get("/books?page=2&page_size=10")
    page3_res = client.get("/books?page=3&page_size=10")

    assert page1_res.status_code == 200
    assert page2_res.status_code == 200
    assert page3_res.status_code == 200

    page1 = page1_res.json()
    page2 = page2_res.json()
    page3 = page3_res.json()

    assert len(page1) == 10
    assert len(page2) == 10
    assert page3 == []

    page1_isbns = {b["isbn"] for b in page1}
    page2_isbns = {b["isbn"] for b in page2}
    assert page1_isbns.isdisjoint(page2_isbns)
    assert len(page1_isbns | page2_isbns) == 20


def test_list_books_custom_pagination() -> None:
    """GET /books supports custom page_size boundaries."""
    # Custom page_size=2 should return 2 different books on page 1 vs page 2.
    page1 = client.get("/books?page=1&page_size=2").json()
    page2 = client.get("/books?page=2&page_size=2").json()

    assert len(page1) == 2
    assert len(page2) == 2
    assert {b["isbn"] for b in page1}.isdisjoint({b["isbn"] for b in page2})


@pytest.mark.parametrize(
    "query_string",
    [
        "page=0",
        "page=-1",
        "page_size=0",
        "page_size=101",
    ],
)
def test_list_books_invalid_pagination_returns_422(query_string: str) -> None:
    """GET /books rejects out-of-range page or page_size values with HTTP 422."""
    # FastAPI query validation should reject invalid page numbers or oversized page_size.
    response = client.get(f"/books?{query_string}")
    assert response.status_code == 422


# --- Get Loan Tests ---


def test_get_loan_success() -> None:
    """GET /loans/{loan_id} returns loan details."""
    # Check out a book, then look up that loan by ID and check the returned fields.
    books = client.get("/books").json()
    available_book = next((b for b in books if b["available_copies"] > 0), None)
    assert available_book is not None

    checkout_response = client.post(
        "/checkout", json={"isbn": available_book["isbn"], "borrower_name": "Diana"}
    )
    loan_id = checkout_response.json()["loan_id"]

    response = client.get(f"/loans/{loan_id}")
    assert response.status_code == 200

    loan = response.json()
    assert loan["loan_id"] == loan_id
    assert loan["borrower_name"] == "Diana"
    assert loan["isbn"] == available_book["isbn"]


def test_get_loan_unknown_returns_404() -> None:
    """GET /loans/{loan_id} with unknown ID returns HTTP 404 with clear error."""
    # Requesting a non-existent loan should return 404 Not Found with a descriptive detail message.
    response = client.get("/loans/nonexistent-loan-id")
    assert response.status_code == 404
    error = response.json()
    assert "detail" in error
    assert "not found" in error["detail"].lower()


# --- Search Tests ---


def test_search_books_exact_title_match_first() -> None:
    """GET /books/search?q=... returns exact title match for seeded catalog."""
    # Searching the exact title "Clean Code" should bring back "Clean Code" at position 0.
    response = client.get("/books/search?q=Clean Code")
    assert response.status_code == 200

    data = response.json()
    assert data["query"] == "Clean Code"
    assert len(data["results"]) >= 1
    assert data["results"][0]["title"] == "Clean Code"


def test_search_books_partial_title_match() -> None:
    """GET /books/search?q=... returns all partial title matches in seeded catalog."""
    # Searching "Clean" should match all 4 "Clean ..." books in our seed catalog.
    response = client.get("/books/search?q=Clean")
    assert response.status_code == 200

    results = response.json()["results"]
    assert len(results) == 4
    for book in results:
        assert "clean" in book["title"].lower()


def test_search_books_author_match() -> None:
    """GET /books/search?q=... returns author matches."""
    # Searching an author name returns every book written by that author.
    response = client.get("/books/search?q=Robert C. Martin")
    assert response.status_code == 200

    results = response.json()["results"]
    assert len(results) == 4
    for book in results:
        assert "robert c. martin" in book["author"].lower()


def test_search_books_ranking_exact_title_before_partial_title_before_author() -> None:
    """GET /books/search?q=... ranks exact title (+10) > partial+author (+8) > partial (+5) > author (+3)."""
    # Build a small controlled catalog inserted in reverse score order so the HTTP result order
    # proves our ranking algorithm works across all four score tiers.
    book_repo = BookRepository()
    copy_repo = CopyRepository()
    loan_repo = LoanRepository()

    seeded = [
        Book(title="Cooking Basics", author="Jane Doe", isbn="isbn-0"),  # 0
        Book(title="Algorithms Unlocked", author="Martin Fowler", isbn="isbn-3"),  # +3
        Book(title="Martin's Testing Guide", author="Alice Smith", isbn="isbn-5"),  # +5
        Book(title="Martin on Design", author="Robert Martin", isbn="isbn-8"),  # +8
        Book(title="Martin", author="Bob Jones", isbn="isbn-10"),  # +10
    ]
    for book in seeded:
        book_repo.add(book)
        copy_repo.add(Copy(copy_id=f"{book.isbn}-c1", book=book, is_available=True))

    custom_service = LibraryService(book_repo, copy_repo, loan_repo)
    app.dependency_overrides[get_service] = lambda: custom_service

    response = client.get("/books/search?q=Martin")
    assert response.status_code == 200

    titles = [book["title"] for book in response.json()["results"]]
    assert titles == [
        "Martin",
        "Martin on Design",
        "Martin's Testing Guide",
        "Algorithms Unlocked",
    ]


def test_search_books_top_10_limit_keeps_highest_scored() -> None:
    """GET /books/search?q=... caps results at 10 while keeping highest-ranked matches."""
    # Insert 12 partial matches before 1 exact match and verify the API caps at 10 with the exact match first.
    book_repo = BookRepository()
    copy_repo = CopyRepository()
    loan_repo = LoanRepository()

    for i in range(12):
        book = Book(title=f"Python Topic {i}", author="Author", isbn=f"isbn-{i}")
        book_repo.add(book)
        copy_repo.add(Copy(copy_id=f"c-{i}", book=book, is_available=True))

    exact = Book(title="Python", author="Guido", isbn="isbn-exact")
    book_repo.add(exact)
    copy_repo.add(Copy(copy_id="c-exact", book=exact, is_available=True))

    custom_service = LibraryService(book_repo, copy_repo, loan_repo)
    app.dependency_overrides[get_service] = lambda: custom_service

    response = client.get("/books/search?q=Python")
    assert response.status_code == 200
    results = response.json()["results"]
    assert len(results) == 10
    assert results[0]["title"] == "Python"


def test_search_books_empty_query_returns_empty() -> None:
    """GET /books/search?q= with empty/blank query returns empty results."""
    # Empty or whitespace-only queries shouldn't match anything.
    for q in ("", "   "):
        response = client.get(f"/books/search?q={q}")
        assert response.status_code == 200
        assert response.json()["results"] == []


def test_search_books_validation_rejects_missing_or_oversized_query() -> None:
    """GET /books/search validates required and bounded q parameter."""
    # Missing q or excessively long q (>200 chars) should be rejected with 422.
    assert client.get("/books/search").status_code == 422
    assert client.get(f"/books/search?q={'a' * 201}").status_code == 422


def test_search_books_case_insensitive() -> None:
    """GET /books/search?q=... is case-insensitive."""
    # Lowercase, uppercase, and mixed-case queries should return identical results.
    results_lower = client.get("/books/search?q=clean code").json()["results"]
    results_upper = client.get("/books/search?q=CLEAN CODE").json()["results"]
    results_mixed = client.get("/books/search?q=ClEaN CoDe").json()["results"]

    assert results_lower == results_upper == results_mixed


# --- End-to-End API Integration Test ---


def test_full_checkout_return_cycle() -> None:
    """Complete checkout -> return cycle works end-to-end."""
    # Walk through a full real-world flow: check availability, borrow a copy,
    # confirm available count drops by 1, return it, and confirm the count goes back up.
    books = client.get("/books?page=1&page_size=20").json()
    available_book = next((b for b in books if b["available_copies"] > 0), None)
    assert available_book is not None

    isbn = available_book["isbn"]
    initial_available = available_book["available_copies"]

    checkout_response = client.post(
        "/checkout", json={"isbn": isbn, "borrower_name": "Eve"}
    )
    assert checkout_response.status_code == 200
    loan_id = checkout_response.json()["loan_id"]

    books_after_checkout = client.get("/books?page=1&page_size=20").json()
    checked_out_book = next(b for b in books_after_checkout if b["isbn"] == isbn)
    assert checked_out_book["available_copies"] == initial_available - 1

    return_response = client.post(f"/return/{loan_id}")
    assert return_response.status_code == 200
    assert return_response.json()["returned"] is True

    books_after_return = client.get("/books?page=1&page_size=20").json()
    returned_book = next(b for b in books_after_return if b["isbn"] == isbn)
    assert returned_book["available_copies"] == initial_available
