import struct
import zlib

import httpx
from rag_ui.api_client import APIClientError, RAGAPIClient


def test_api_client_rejects_oversized_json_response():
    response = httpx.Response(
        200,
        content=b"x" * (1024 * 1024 + 1),
        headers={"content-type": "application/json"},
    )
    try:
        RAGAPIClient._response_json(response)
    except APIClientError as exc:
        assert "1 MiB" in str(exc)
    else:
        raise AssertionError("Oversized API JSON response must be rejected")


def test_api_client_rejects_invalid_utf8_json():
    response = httpx.Response(
        200,
        content=b"\xff",
        headers={"content-type": "application/json"},
    )
    try:
        RAGAPIClient._response_json(response)
    except APIClientError as exc:
        assert "invalid JSON" in str(exc)
    else:
        raise AssertionError("Invalid UTF-8 API JSON must be rejected")


def test_api_client_rejects_duplicate_and_nonstandard_json():
    for content in (b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":Infinity}'):
        response = httpx.Response(
            200,
            content=content,
            headers={"content-type": "application/json"},
        )
        try:
            RAGAPIClient._response_json(response)
        except APIClientError as exc:
            assert "invalid JSON" in str(exc)
        else:
            raise AssertionError("Ambiguous API JSON must be rejected")


class ChunkStream(httpx.SyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks

    def __iter__(self):
        yield from self.chunks


def png_bytes(width=1, height=1):
    def chunk(kind, data):
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00\x00"))
        + chunk(b"IEND", b"")
    )


def client_with_transport(handler):
    client = RAGAPIClient("http://api:8000", token="test-token")
    client.session_id = "session-id"
    client.session_credential = "session-credential"
    client._http.close()
    client._http = httpx.Client(transport=httpx.MockTransport(handler))
    return client


def test_index_build_status_returns_validated_global_progress():
    seen = []

    def respond(request):
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "index_build_active": True,
                "progress": {
                    "state": "running",
                    "repository_label": "Managed - Repository One",
                    "phase": "Embedding",
                    "completed": 2,
                    "total": 5,
                    "elapsed": 3.1,
                },
            },
        )

    client = client_with_transport(respond)
    try:
        status = client.index_build_status()
    finally:
        client.close()

    assert status["index_build_active"]
    assert status["progress"]["phase"] == "Embedding"
    assert seen[0].url.path == "/v1/index-build-status"
    assert seen[0].headers["X-Session-ID"] == "session-id"


def test_index_build_status_rejects_invalid_progress():
    client = client_with_transport(
        lambda _request: httpx.Response(
            200,
            json={
                "index_build_active": True,
                "progress": {
                    "state": "running",
                    "repository_label": "Repository One",
                    "phase": "Embedding",
                    "completed": 6,
                    "total": 5,
                    "elapsed": 3.1,
                },
            },
        )
    )
    try:
        try:
            client.index_build_status()
        except APIClientError as exc:
            assert "invalid index-build progress" in str(exc)
        else:
            raise AssertionError("Invalid progress must be rejected")
    finally:
        client.close()


def test_mermaid_render_posts_with_session_auth_and_returns_png():
    image = png_bytes()
    seen = []

    def respond(request):
        seen.append(request)
        return httpx.Response(200, headers={"content-type": "image/png"}, content=image)

    client = client_with_transport(respond)
    try:
        assert client.render_mermaid("flowchart LR\n A --> B") == image
    finally:
        client.close()

    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == "/v1/mermaid-renders"
    assert request.headers["Authorization"] == "Bearer test-token"
    assert request.headers["X-Session-ID"] == "session-id"
    assert request.headers["X-Session-Credential"] == "session-credential"
    assert request.extensions["timeout"]["read"] > 12
    assert request.read() == b'{"source":"flowchart LR\\n A --> B"}'


def test_mermaid_render_reports_renderer_unavailable_without_falling_back():
    def respond(_request):
        return httpx.Response(
            503,
            headers={"content-type": "application/json"},
            json={
                "error": {
                    "code": "renderer_unavailable",
                    "message": "The Mermaid preview is unavailable.",
                }
            },
        )

    client = client_with_transport(respond)
    try:
        try:
            client.render_mermaid("flowchart LR\n A --> B")
        except APIClientError as exc:
            assert exc.code == "renderer_unavailable"
            assert "The Mermaid preview is unavailable." in str(exc)
        else:
            raise AssertionError("Unavailable Mermaid renderer must be surfaced")
    finally:
        client.close()


def test_mermaid_render_rejects_wrong_content_type_and_malformed_png():
    for headers, content in (
        ({"content-type": "text/html"}, png_bytes()),
        ({"content-type": "image/png"}, b"<html>not an image</html>"),
        ({"content-type": "image/png"}, png_bytes()[:-1]),
    ):
        client = client_with_transport(
            lambda _request, headers=headers, content=content: httpx.Response(
                200, headers=headers, content=content
            )
        )
        try:
            try:
                client.render_mermaid("flowchart LR")
            except APIClientError as exc:
                assert "PNG" in str(exc)
            else:
                raise AssertionError("Invalid Mermaid PNG response must be rejected")
        finally:
            client.close()


def test_mermaid_render_rejects_oversized_or_oversized_dimensions():
    oversized_stream = ChunkStream([b"x" * (4 * 1024 * 1024), b"x"])
    cases = (
        lambda: httpx.Response(
            200,
            headers={"content-type": "image/png"},
            stream=oversized_stream,
        ),
        lambda: httpx.Response(
            200,
            headers={"content-type": "image/png"},
            content=png_bytes(width=2049),
        ),
    )

    for response_factory in cases:
        client = client_with_transport(lambda _request: response_factory())
        try:
            try:
                client.render_mermaid("flowchart LR")
            except APIClientError as exc:
                assert "4 MiB" in str(exc) or "dimensions" in str(exc)
            else:
                raise AssertionError("Unsafe Mermaid PNG response must be rejected")
        finally:
            client.close()


def test_mermaid_render_retries_invalid_session_credential():
    responses = iter(
        (
            httpx.Response(
                403,
                headers={"content-type": "application/json"},
                json={
                    "error": {
                        "code": "invalid_session_credential",
                        "message": "Retry with a fresh session.",
                    }
                },
            ),
            httpx.Response(
                201,
                headers={"content-type": "application/json"},
                json={
                    "session_id": "fresh-session",
                    "session_credential": "fresh-credential",
                },
            ),
            httpx.Response(
                200,
                headers={"content-type": "image/png"},
                content=png_bytes(),
            ),
        )
    )
    requests = []

    def respond(request):
        requests.append(request)
        return next(responses)

    client = client_with_transport(respond)
    try:
        assert client.render_mermaid("flowchart LR") == png_bytes()
    finally:
        client.close()

    assert [request.url.path for request in requests] == [
        "/v1/mermaid-renders",
        "/v1/sessions",
        "/v1/mermaid-renders",
    ]
    assert requests[-1].headers["X-Session-ID"] == "fresh-session"


def test_api_client_stream_accepts_normal_response():
    client = RAGAPIClient("http://api:8000", token="test-token")
    chunks = [b'{"ok":', b"true}", b""]
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            headers={"content-type": "application/json"},
            stream=ChunkStream(chunks),
        )
    )
    client._http.close()
    client._http = httpx.Client(transport=transport)
    response, body = client._stream_request(
        "GET",
        "/v1/repositories",
        headers=client._client_headers(),
    )
    assert response.status_code == 200
    assert body == {"ok": True}
    client.close()


def test_api_client_stream_rejects_response_over_one_mib():
    client = RAGAPIClient("http://api:8000", token="test-token")
    first = b"x" * (1024 * 1024)
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            headers={"content-type": "application/json"},
            stream=ChunkStream([first, b"x"]),
        )
    )
    client._http.close()
    client._http = httpx.Client(transport=transport)
    try:
        client._stream_request(
            "GET",
            "/v1/repositories",
            headers=client._client_headers(),
        )
    except APIClientError as exc:
        assert "1 MiB" in str(exc)
    else:
        raise AssertionError("Oversized streamed API response must be rejected")
    finally:
        client.close()
