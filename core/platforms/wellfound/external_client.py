"""Pure-HTTP Wellfound GraphQL client using curl_cffi Chrome TLS/JA3 impersonation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from curl_cffi import requests as curl_requests

from core.platforms.wellfound.graphql import WELLFOUND_GRAPHQL_URL, GraphQLHTTPError, GraphQLQueryError, with_retry


class WellfoundExternalClient:
    """High-throughput HTTP client reusing browser cookies + CSRF via curl_cffi."""

    def __init__(self, session_json_path: str = "session.json") -> None:
        target = Path(session_json_path)
        if not target.exists():
            raise FileNotFoundError(
                f"{session_json_path} not found. Export authenticated Wellfound cookies + csrf_token first."
            )
        data = json.loads(target.read_text(encoding="utf-8"))
        self.session: Any = curl_requests.Session(impersonate="chrome124")
        self.session.cookies.update(data.get("cookies") or {})
        self.csrf = str(data.get("csrf_token") or "")
        self.url = WELLFOUND_GRAPHQL_URL

    def graphql(
        self,
        operation_name: str,
        query: str | None = None,
        variables: dict[str, Any] | None = None,
        max_retries: int = 3,
        operation_id: str | None = None,
    ) -> dict[str, Any]:
        """Execute a GraphQL request with Chrome TLS impersonation and retry."""
        body_obj: dict[str, Any] = {
            "operationName": operation_name,
            "variables": variables or {},
        }
        if operation_id:
            body_obj["extensions"] = {"operationId": operation_id}
        if query and not operation_id:
            body_obj["query"] = query

        def _post_once() -> dict[str, Any]:
            headers = {
                "Content-Type": "application/json",
                "Accept": "*/*",
                "X-Apollo-Operation-Name": operation_name,
                "X-Requested-With": "XMLHttpRequest",
                "Origin": "https://wellfound.com",
                "Referer": "https://wellfound.com/jobs",
            }
            if self.csrf:
                headers["X-CSRF-Token"] = self.csrf

            resp = self.session.post(
                self.url,
                data=json.dumps(body_obj),
                headers=headers,
                timeout=30,
            )
            if resp.status_code != 200:
                raise GraphQLHTTPError(
                    operation_name=operation_name,
                    status=resp.status_code,
                    body=resp.text,
                )

            payload = resp.json()
            errors = payload.get("errors")
            if errors:
                raise GraphQLQueryError(operation_name=operation_name, errors=errors)
            return payload

        return with_retry(_post_once, max_retries=max_retries)
