"""Server-to-server HTTP client for the local Repository Assistant API."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

import httpx
from rag_repo.api.auth import load_restricted_token_file, strict_json_loads

MAX_API_RESPONSE_BYTES = 1024 * 1024


class APIClientError(RuntimeError):
    """Safe actionable API client failure."""

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class RAGAPIClient:
    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        token_file: str | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token_file = Path(token_file) if token_file else None
        if not self.base_url.startswith(("http://", "https://")):
            raise APIClientError("RAG_API_URL must be an HTTP or HTTPS URL.")
        if token is None:
            if token_file:
                try:
                    token = load_restricted_token_file(Path(token_file))
                except PermissionError as exc:
                    raise APIClientError(
                        f"API credential file is unavailable or unsafe: {exc}"
                    ) from exc
            else:
                token = os.environ.get("RAG_API_CLIENT_TOKEN", "").strip()
        if not token:
            raise APIClientError(
                "RAG_API_TOKEN_FILE or RAG_API_CLIENT_TOKEN is required for API authentication."
            )
        self.token = token
        self.timeout = timeout
        self.session_id: str | None = None
        self.session_credential: str | None = None
        self._http = httpx.Client(timeout=timeout, trust_env=False)

    def close(self) -> None:
        self._http.close()

    def _client_headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
        }

    def _session_headers(self) -> dict[str, str]:
        if not self.session_id or not self.session_credential:
            raise APIClientError("Create an API session before using RAG operations.")
        return {
            **self._client_headers(),
            "X-Session-ID": self.session_id,
            "X-Session-Credential": self.session_credential,
        }

    def create_session(self) -> dict:
        response, body = self._stream_request(
            "POST",
            "/v1/sessions",
            headers=self._client_headers(),
            timeout=self.timeout,
        )
        if response.status_code != 201:
            self._raise(body)
        self.session_id = body["session_id"]
        self.session_credential = body["session_credential"]
        return body

    def ensure_session(self) -> dict:
        if self.session_id and self.session_credential:
            return {"session_id": self.session_id}
        return self.create_session()

    def clear_session(self) -> None:
        self.session_id = None
        self.session_credential = None

    def _stream_request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str],
        **kwargs: Any,
    ) -> tuple[httpx.Response, dict]:
        try:
            with self._http.stream(
                method,
                f"{self.base_url}{path}",
                headers=headers,
                **kwargs,
            ) as response:
                declared = response.headers.get("content-length")
                if declared:
                    try:
                        if int(declared) > MAX_API_RESPONSE_BYTES:
                            raise APIClientError("The RAG API response exceeds 1 MiB.")
                    except ValueError:
                        pass
                chunks = bytearray()
                for chunk in response.iter_bytes():
                    if len(chunks) + len(chunk) > MAX_API_RESPONSE_BYTES:
                        raise APIClientError("The RAG API response exceeds 1 MiB.")
                    chunks.extend(chunk)
                try:
                    body = strict_json_loads(chunks.decode("utf-8"))
                except (
                    json.JSONDecodeError,
                    UnicodeDecodeError,
                    ValueError,
                    RecursionError,
                ) as exc:
                    raise APIClientError("The RAG API returned invalid JSON.") from exc
                if not isinstance(body, dict):
                    raise APIClientError("The RAG API returned an invalid response.")
                return response, body
        except APIClientError:
            raise
        except httpx.HTTPError as exc:
            raise APIClientError(f"Could not reach the RAG API: {exc}") from exc

    def _request(
        self,
        method: str,
        path: str,
        *,
        session: bool = True,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> tuple[httpx.Response, dict]:
        request_headers = headers or (
            self._session_headers() if session else self._client_headers()
        )
        response, body = self._stream_request(
            method,
            path,
            headers=request_headers,
            **kwargs,
        )
        error = body.get("error")
        if (
            response.status_code == 403
            and isinstance(error, dict)
            and error.get("code") == "invalid_session_credential"
        ):
            self.clear_session()
            self.create_session()
            request_headers = headers or self._session_headers()
            # A caller-supplied Idempotency-Key remains unchanged on the retry.
            if headers is not None:
                request_headers = {
                    **headers,
                    "X-Session-ID": self.session_id or "",
                    "X-Session-Credential": self.session_credential or "",
                }
            response, body = self._stream_request(
                method,
                path,
                headers=request_headers,
                **kwargs,
            )
        if response.status_code == 401 and self.token_file is not None:
            try:
                refreshed = load_restricted_token_file(self.token_file)
            except PermissionError as exc:
                raise APIClientError(
                    f"API credential file is unavailable or unsafe: {exc}"
                ) from exc
            if refreshed != self.token:
                self.token = refreshed
                self.clear_session()
                self.create_session()
                request_headers = headers or self._session_headers()
                if headers is not None:
                    request_headers = {
                        **headers,
                        "Authorization": f"Bearer {self.token}",
                        "X-Session-ID": self.session_id or "",
                        "X-Session-Credential": self.session_credential or "",
                    }
                response, body = self._stream_request(
                    method,
                    path,
                    headers=request_headers,
                    **kwargs,
                )
        return response, body

    def repositories(self) -> dict:
        response, body = self._request(
            "GET",
            "/v1/repositories",
            timeout=self.timeout,
        )
        if response.status_code != 200:
            self._raise(body)
        return body

    def index_build_active(self) -> bool:
        response, body = self._request(
            "GET",
            "/v1/index-build-status",
            timeout=self.timeout,
        )
        if response.status_code != 200:
            self._raise(body)
        active = body.get("index_build_active")
        if not isinstance(active, bool):
            raise APIClientError("The API returned an invalid index-build status.")
        return active

    def index_snapshot_status(self) -> dict[str, str | None]:
        response, body = self._request(
            "GET",
            "/v1/index-snapshot-status",
            timeout=self.timeout,
        )
        if response.status_code != 200:
            self._raise(body)
        generations = body.get("repository_generations")
        if not isinstance(generations, dict) or any(
            not isinstance(repository_id, str)
            or (generation is not None and not isinstance(generation, str))
            for repository_id, generation in generations.items()
        ):
            raise APIClientError("The API returned an invalid repository generation snapshot.")
        return generations

    def models(self) -> dict:
        response, body = self._request(
            "GET",
            "/v1/models",
            timeout=self.timeout,
        )
        if response.status_code != 200:
            self._raise(body)
        return body

    def recheck_models(self) -> dict:
        response, body = self._request(
            "POST",
            "/v1/model-checks",
            timeout=self.timeout,
        )
        if response.status_code != 200:
            self._raise(body)
        return body

    def load_model(self, model: str) -> dict:
        response, body = self._request(
            "POST",
            "/v1/model-load-jobs",
            headers={
                **self._session_headers(),
                "Idempotency-Key": str(uuid.uuid4()),
            },
            json={"model": model},
            timeout=(5, 125),
        )
        if response.status_code not in (200, 202):
            self._raise(body)
        return body

    def start_index_build(self, repository_id: str) -> dict:
        response, body = self._request(
            "POST",
            f"/v1/repositories/{repository_id}/index-jobs",
            headers={
                **self._session_headers(),
                "Idempotency-Key": str(uuid.uuid4()),
            },
            timeout=self.timeout,
        )
        if response.status_code not in (200, 202):
            self._raise(body)
        return body

    def start_answer(
        self,
        *,
        question: str,
        repository_scope: str,
        model: str,
        method: str,
    ) -> dict:
        response, body = self._request(
            "POST",
            "/v1/answer-jobs",
            headers={
                **self._session_headers(),
                "Idempotency-Key": str(uuid.uuid4()),
            },
            json={
                "question": question,
                "repository_scope": repository_scope,
                "model": model,
                "method": method,
            },
            timeout=self.timeout,
        )
        if response.status_code not in (200, 202):
            self._raise(body)
        return body

    def start_answer_job(self, **request: Any) -> dict:
        return self.start_answer(**request)

    def job(self, job_id: str) -> dict:
        response, body = self._request(
            "GET",
            f"/v1/jobs/{job_id}",
            timeout=self.timeout,
        )
        if response.status_code not in (200,):
            self._raise(body)
        return body

    def cancel_job(self, job_id: str) -> dict:
        response, body = self._request(
            "POST",
            f"/v1/jobs/{job_id}/cancel",
            timeout=self.timeout,
        )
        if response.status_code not in (200,):
            self._raise(body)
        return body

    @staticmethod
    def _response_json(response: httpx.Response) -> dict:
        if len(response.content) > 1024 * 1024:
            raise APIClientError("The RAG API response exceeds 1 MiB.")
        try:
            body = strict_json_loads(response.content.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError, RecursionError):
            raise APIClientError("The RAG API returned invalid JSON.")
        if not isinstance(body, dict):
            raise APIClientError("The RAG API returned an invalid response.")
        return body

    @staticmethod
    def _raise(body: dict) -> None:
        error = body.get("error")
        if isinstance(error, dict):
            code = error.get("code", "api_error")
            message = error.get("message", "The RAG API request failed.")
            raise APIClientError(f"{code}: {message}", code=code)
        raise APIClientError("The RAG API request failed.", code="api_error")


APIClient = RAGAPIClient
