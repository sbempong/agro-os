"""Column types shared by the models."""

from sqlalchemy import Numeric

# Exact in the database, a plain float in Python. Code that divides or splits an
# amount should convert it with Decimal(str(value)) first.
MONEY = Numeric(18, 2, asdecimal=False)
