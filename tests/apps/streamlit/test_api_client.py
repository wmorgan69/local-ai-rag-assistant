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
