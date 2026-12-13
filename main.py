"""FastAPI REST API for the library lending service."""

from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path as ApiPath, Query
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from library_service import LibraryService
from models import (
    Book,
    Loan,
    LoanAlreadyReturnedError,
    LoanNotFoundError,
    NoCopyAvailableError,
)
from seed import seed_catalog
from store import BookRepository, CopyRepository, LoanRepository

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"


# --- Pydantic Models for Request/Response ---


class CheckoutRequest(BaseModel):
    isbn: str = Field(..., min_length=1, max_length=32, description="ISBN of the book to check out")
    borrower_name: str = Field(..., min_length=1, max_length=120, description="Name of the borrower")


class LoanResponse(BaseModel):
    loan_id: str
    copy_id: str
    isbn: str
    title: str
    author: str
    borrower_name: str
    due_date: date
    returned: bool


CheckoutResponse = LoanResponse
ReturnResponse = LoanResponse


class BookResponse(BaseModel):
    isbn: str
    title: str
    author: str
    total_copies: int
    available_copies: int


class SearchResponse(BaseModel):
    query: str
    results: list[BookResponse]


class ErrorResponse(BaseModel):
    detail: str


# --- App Setup ---

app = FastAPI(
    title="Library Lending API",
    description="REST API for a library lending service with search, checkout, and return functionality.",
    version="1.0.0",
)

if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def add_security_headers(request, call_next):
    """Attach basic defensive HTTP security headers to all responses."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


# --- Dependency: Shared Service Instance ---

_book_repo: BookRepository
_copy_repo: CopyRepository
_loan_repo: LoanRepository
_service: LibraryService


def get_service() -> LibraryService:
    """Return the shared LibraryService instance."""
    return _service


ServiceDep = Annotated[LibraryService, Depends(get_service)]


def initialize_service() -> None:
    """Initialize repositories and service with seed data."""
    global _book_repo, _copy_repo, _loan_repo, _service
    _book_repo, _copy_repo = seed_catalog()
    _loan_repo = LoanRepository()
    _service = LibraryService(
        book_repo=_book_repo,
        copy_repo=_copy_repo,
        loan_repo=_loan_repo,
    )


initialize_service()


# --- Helper Functions ---


def _loan_to_response(loan: Loan) -> LoanResponse:
    """Convert a Loan domain model to LoanResponse."""
    return LoanResponse(
        loan_id=loan.loan_id,
        copy_id=loan.copy.copy_id,
        isbn=loan.copy.book.isbn,
        title=loan.copy.book.title,
        author=loan.copy.book.author,
        borrower_name=loan.borrower_name,
        due_date=loan.due_date,
        returned=loan.returned,
    )


def _book_to_response(book: Book, copy_counts: dict[str, tuple[int, int]]) -> BookResponse:
    """Convert a Book domain model to BookResponse using precomputed copy counts."""
    total, available = copy_counts.get(book.isbn, (0, 0))
    return BookResponse(
        isbn=book.isbn,
        title=book.title,
        author=book.author,
        total_copies=total,
        available_copies=available,
    )


# --- API Endpoints ---


@app.post(
    "/checkout",
    response_model=LoanResponse,
    responses={
        409: {"model": ErrorResponse, "description": "No copy available or ISBN not found"},
        400: {"model": ErrorResponse, "description": "Invalid borrower name"},
    },
    summary="Check out a book copy",
)
def checkout(request: CheckoutRequest, service: ServiceDep) -> LoanResponse:
    """Check out an available copy of a book by ISBN."""
    try:
        loan = service.checkout(request.isbn, request.borrower_name)
    except NoCopyAvailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return _loan_to_response(loan)


@app.post(
    "/return/{loan_id}",
    response_model=LoanResponse,
    responses={
        404: {"model": ErrorResponse, "description": "Loan not found"},
        409: {"model": ErrorResponse, "description": "Loan already returned"},
    },
    summary="Return a checked-out book copy",
)
def return_copy(
    loan_id: Annotated[str, ApiPath(min_length=1, max_length=64)],
    service: ServiceDep,
) -> LoanResponse:
    """Return a previously checked-out copy by loan ID."""
    try:
        loan = service.return_copy(loan_id)
    except LoanNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LoanAlreadyReturnedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return _loan_to_response(loan)


@app.get(
    "/books",
    response_model=list[BookResponse],
    summary="List all books with copy availability",
)
def list_books(
    service: ServiceDep,
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(10, ge=1, le=100, description="Number of items per page"),
) -> list[BookResponse]:
    """List books with total and available copy counts, paginated by page and page_size."""
    books = service.list_books()
    start = (page - 1) * page_size
    paginated_books = books[start : start + page_size]

    copy_counts = service.get_copy_counts()
    return [_book_to_response(book, copy_counts) for book in paginated_books]


@app.get(
    "/books/search",
    response_model=SearchResponse,
    summary="Search books with relevance ranking",
)
def search_books(
    service: ServiceDep,
    q: str = Query(..., max_length=200, description="Search query string"),
) -> SearchResponse:
    """Search books by title/author with relevance ranking (exact title > partial title > author)."""
    results = service.search_books(q)
    copy_counts = service.get_copy_counts()
    return SearchResponse(
        query=q,
        results=[_book_to_response(book, copy_counts) for book in results],
    )


@app.get(
    "/loans/{loan_id}",
    response_model=LoanResponse,
    responses={404: {"model": ErrorResponse, "description": "Loan not found"}},
    summary="Get loan details by ID",
)
def get_loan(
    loan_id: Annotated[str, ApiPath(min_length=1, max_length=64)],
    service: ServiceDep,
) -> LoanResponse:
    """Get details of a specific loan by loan ID."""
    try:
        loan = service.get_loan(loan_id)
    except LoanNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _loan_to_response(loan)


# --- Lightweight UI ---


@app.get("/", response_class=HTMLResponse, summary="Serve the library dashboard UI")
def dashboard() -> HTMLResponse:
    """Serve the single-page HTML/JS dashboard."""
    index_path = STATIC_DIR / "index.html"
    return HTMLResponse(content=index_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
