"""Domain models for the library lending service."""
#Automatically generates __init__, __repr__, and __eq__ for classes that mostly hold data, saving you from writing repetitive boilerplate.
from dataclasses import dataclass 
#Loan due dates are calendar dates, so using date is cleaner and less error-prone than storing dates as plain strings.
from datetime import date
@dataclass
class Book:
   #book title
    title: str
    author: str
    isbn: str
@dataclass
class Copy:
    #physical copy of book
    copy_id: str
    book: Book
    is_available: bool = True
@dataclass
class Loan:
    #loan - active or complete
    loan_id: str
    copy: Copy
    borrower_name: str
    due_date: date
    returned: bool = False

class NoCopyAvailableError(Exception): # when no copy exists for book ISBN
    pass


class LoanNotFoundError(Exception): # when loan ID does not exist 
    pass


class LoanAlreadyReturnedError(Exception): # retrun a load that is already returned 
    pass