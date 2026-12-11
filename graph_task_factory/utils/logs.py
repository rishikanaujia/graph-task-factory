"""What is kept out of the services' logs.

The web server writes a line for each request, with its address. A search of a
graph carries the value searched for in that address (`?q=...`), and a page of
values names a table and a column: words from a customer's database, in a log
that is read by whoever runs the installation and may be sent elsewhere. The
line is kept, without what follows the question mark.
"""

from __future__ import annotations

import logging

ACCESS_LOGGER = "uvicorn.access"


class WithoutQueries(logging.Filter):
    """Cuts the query from the address in the web server's line for a request."""

    def filter(self, record: logging.LogRecord) -> bool:
        # uvicorn's line is made from (caller, method, address, HTTP version, status).
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str) and "?" in args[2]:
            record.args = (*args[:2], args[2].split("?", 1)[0] + "?…", *args[3:])
        return True


def keep_queries_out_of_the_access_log() -> None:
    """Put the filter on the web server's request log, once."""
    logger = logging.getLogger(ACCESS_LOGGER)
    if not any(isinstance(f, WithoutQueries) for f in logger.filters):
        logger.addFilter(WithoutQueries())
