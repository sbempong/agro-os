"""Shared application constants."""

MAX_PAGE_SIZE = 100

# Page size for the dashboard's own list endpoints. Larger than MAX_PAGE_SIZE so
# a few thousand members load in a handful of requests on a slow connection.
DASHBOARD_PAGE_SIZE = 500

# Trust score from which a member qualifies for credit.
CREDIT_ELIGIBLE_SCORE = 68
