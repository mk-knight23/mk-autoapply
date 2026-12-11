"""In-page GraphQL fetch wrapper supporting Apollo Persisted Queries and transient retry."""

from __future__ import annotations

import json
import random
import time
from typing import Any, Callable, TypeVar

from playwright.sync_api import Page

from core.common.logger import get_logger

logger = get_logger(__name__)
WELLFOUND_GRAPHQL_URL = "https://wellfound.com/graphql"
T = TypeVar("T")


class GraphQLHTTPError(RuntimeError):
    """Raised when the GraphQL endpoint returns a non-200 HTTP response."""

    def __init__(self, operation_name: str, status: int, body: str) -> None:
        self.operation_name = operation_name
        self.status = status
        self.body = body
        super().__init__(
            f"GraphQL HTTP {status} during {operation_name}: {body[:300]}"
        )


class GraphQLQueryError(RuntimeError):
    """Raised when the GraphQL response payload contains top-level errors."""

    def __init__(self, operation_name: str, errors: list[dict[str, Any]]) -> None:
        self.operation_name = operation_name
        self.errors = errors
        messages = "; ".join(str(err.get("message", err)) for err in errors)
        super().__init__(f"GraphQL errors during {operation_name}: {messages}")


def with_retry(
    fn: Callable[[], T],
    max_retries: int = 3,
    base_delay: float = 2.0,
) -> T:
    """Execute fn() with exponential backoff + jitter on transient failures."""
    for attempt in range(max_retries):
        try:
            return fn()
        except GraphQLQueryError:
            raise
        except GraphQLHTTPError as exc:
            if 400 <= exc.status < 500 and exc.status != 429:
                raise
            if attempt == max_retries - 1:
                raise
            delay = base_delay * (2 ** attempt) + random.uniform(0.0, 1.0)
            logger.warning("Transient HTTP %d; retry %d/%d in %.1fs", exc.status, attempt + 1, max_retries, delay)
            time.sleep(delay)
        except Exception as exc:
            if attempt == max_retries - 1:
                raise
            delay = base_delay * (2 ** attempt) + random.uniform(0.0, 1.0)
            logger.warning("Transient error (%s); retry %d/%d in %.1fs", exc, attempt + 1, max_retries, delay)
            time.sleep(delay)
    raise RuntimeError("Unreachable retry loop exit")


_IN_PAGE_FETCH_JS = """
async ({ url, operationName, bodyJson }) => {
  const csrfMeta = document.querySelector('meta[name="csrf-token"]');
  let csrfToken = csrfMeta ? csrfMeta.getAttribute('content') : '';
  if (!csrfToken) {
    const match = document.cookie.match(/(?:^|;\\s*)(?:csrf-token|XSRF-TOKEN)=([^;]+)/i);
    if (match) csrfToken = decodeURIComponent(match[1]);
  }

  const headers = {
    'Content-Type': 'application/json',
    'Accept': '*/*',
    'X-Apollo-Operation-Name': operationName,
    'X-Requested-With': 'XMLHttpRequest',
  };
  if (csrfToken) {
    headers['X-CSRF-Token'] = csrfToken;
  }

  const resp = await fetch(url, {
    method: 'POST',
    credentials: 'include',
    headers,
    body: bodyJson,
  });

  const text = await resp.text();
  return {
    ok: resp.ok,
    status: resp.status,
    text,
  };
}
"""


def graphql(
    page: Page,
    operation_name: str,
    query: str | None = None,
    variables: dict[str, Any] | None = None,
    max_retries: int = 3,
    operation_id: str | None = None,
) -> dict[str, Any]:
    """Execute a Wellfound GraphQL request inside the live page context via fetch()."""
    body_obj: dict[str, Any] = {
        "operationName": operation_name,
        "variables": variables or {},
    }
    if operation_id:
        body_obj["extensions"] = {"operationId": operation_id}
    if query and not operation_id:
        body_obj["query"] = query

    body_json = json.dumps(body_obj)

    def _run_once() -> dict[str, Any]:
        result = page.evaluate(
            _IN_PAGE_FETCH_JS,
            {
                "url": WELLFOUND_GRAPHQL_URL,
                "operationName": operation_name,
                "bodyJson": body_json,
            },
        )

        status = int(result.get("status", 0))
        body_text = str(result.get("text", ""))
        if not result.get("ok") or status != 200:
            raise GraphQLHTTPError(operation_name=operation_name, status=status, body=body_text)

        try:
            payload = json.loads(body_text)
        except json.JSONDecodeError as exc:
            raise GraphQLHTTPError(
                operation_name=operation_name,
                status=status,
                body=f"Invalid JSON response: {body_text[:300]}",
            ) from exc

        errors = payload.get("errors")
        if errors:
            raise GraphQLQueryError(operation_name=operation_name, errors=errors)

        return payload

    return with_retry(_run_once, max_retries=max_retries)
