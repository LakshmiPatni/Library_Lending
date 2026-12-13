"""Seed data helper for the library lending service."""

from models import Book, Copy
from store import BookRepository, CopyRepository


def seed_catalog() -> tuple[BookRepository, CopyRepository]:
    """Create and populate repositories with at least 20 varied books.

    Includes multiple copies per book and intentional overlapping words
    across titles and authors (e.g., "Clean Code", "Clean Architecture",
    "The Clean Coder", "Python Crash Course", "Fluent Python",
    "Effective Python", etc.) so exact-match vs. partial-match ranking
    is clearly visible and testable.
    """
    book_repo = BookRepository()
    copy_repo = CopyRepository()

    # Define the catalog: (title, author, isbn, num_copies)
    catalog = [
        ("Clean Code", "Robert C. Martin", "978-0132350884", 3),
        ("Clean Architecture", "Robert C. Martin", "978-0134494166", 2),
        ("The Clean Coder", "Robert C. Martin", "978-0137081073", 2),
        ("Clean Agile", "Robert C. Martin", "978-0135781869", 1),
        ("Python Crash Course", "Eric Matthes", "978-1593279288", 3),
        ("Fluent Python", "Luciano Ramalho", "978-1492056355", 2),
        ("Effective Python", "Brett Slatkin", "978-0134853987", 2),
        ("Python Cookbook", "David Beazley", "978-1449340377", 1),
        ("Automate the Boring Stuff with Python", "Al Sweigart", "978-1593279929", 2),
        ("Design Patterns", "Erich Gamma", "978-0201633610", 2),
        ("Domain-Driven Design", "Eric Evans", "978-0321125217", 2),
        ("Refactoring", "Martin Fowler", "978-0134757599", 2),
        ("Working Effectively with Legacy Code", "Michael Feathers", "978-0131177055", 1),
        ("Test Driven Development", "Kent Beck", "978-0321146533", 2),
        ("Continuous Delivery", "Jez Humble", "978-0321601919", 1),
        ("The Pragmatic Programmer", "David Thomas", "978-0135957059", 3),
        ("Code Complete", "Steve McConnell", "978-0735619678", 2),
        ("Structure and Interpretation of Computer Programs", "Harold Abelson", "978-0262510875", 1),
        ("Introduction to Algorithms", "Thomas Cormen", "978-0262033848", 2),
        ("Art of Computer Programming", "Donald Knuth", "978-0201896831", 1),
    ]

    for title, author, isbn, num_copies in catalog:
        book = Book(title=title, author=author, isbn=isbn)
        book_repo.add(book)
        for i in range(num_copies):
            copy = Copy(copy_id=f"{isbn}-copy-{i+1}", book=book, is_available=True)
            copy_repo.add(copy)

    return book_repo, copy_repo