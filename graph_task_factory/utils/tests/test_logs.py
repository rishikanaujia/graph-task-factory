"""What is kept out of the services' logs: the query of a request's address."""

from __future__ import annotations

import logging

from graph_task_factory.utils.logs import ACCESS_LOGGER, WithoutQueries, keep_queries_out_of_the_access_log


def line(address: str) -> str:
    args = ("10.0.0.2:5123", "GET", address, "1.1", 200)
    record = logging.LogRecord(ACCESS_LOGGER, logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', args, None)
    assert WithoutQueries().filter(record)
    return record.getMessage()


def test_a_value_searched_for_is_not_in_the_line_for_its_request() -> None:
    """The address is kept as far as the question mark; what was searched for, and which table and column a
    page of values was of, are not. A request with no query is written as it was."""
    searched = line("/api/workspaces/w/connections/c/graph/search?q=alice%40example.com")
    assert searched == '10.0.0.2:5123 - "GET /api/workspaces/w/connections/c/graph/search?… HTTP/1.1" 200'
    assert "alice" not in searched
    assert "salary" not in line("/v1/stores/c/b/values?table=staff&column=salary&offset=0")
    assert line("/api/health") == '10.0.0.2:5123 - "GET /api/health HTTP/1.1" 200'


def test_the_filter_is_put_on_the_request_log_once_and_leaves_other_lines_alone() -> None:
    """Asked for twice, it is there once. A line of another shape passes untouched."""
    keep_queries_out_of_the_access_log()
    keep_queries_out_of_the_access_log()
    assert sum(isinstance(f, WithoutQueries) for f in logging.getLogger(ACCESS_LOGGER).filters) == 1
    other = logging.LogRecord("x", logging.INFO, "", 0, "started %s?%s", ("a", "b"), None)
    assert WithoutQueries().filter(other) and other.getMessage() == "started a?b"
