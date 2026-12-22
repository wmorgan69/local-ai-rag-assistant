"""Synthetic, disposable API for the desktop browser test; contains no repository data."""

import json
import struct
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = "synthetic-desktop-token-0123456789"
DIAGRAM_SOURCE = "graph LR\n  A[Start] --> B[Finish]"
state = {
    "events": [],
    "jobs": {},
    "sessions": {},
    "expired_sessions": [],
    "generation": 1,
    "offline": False,
    "mermaid_attempts": 0,
}


def synthetic_png():
    def chunk(kind, data):
        content = kind + data
        return struct.pack(">I", len(data)) + content + struct.pack(">I", zlib.crc32(content))

    width, height = 240, 96
    row = b"\x00" + bytes((255, 0, 220)) * width
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b"")
    )


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def reply(self, status, value):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_request(self):
        path = self.path
        size = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(size)) if size else {}
        if path == "/_test/state":
            return self.reply(200, state)
        if path == "/_test/offline":
            state["offline"] = body["offline"]
            return self.reply(200, {"ok": True})
        if path == "/_test/expire":
            state["expired_sessions"].append(body["session_id"])
            return self.reply(200, {"ok": True})
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            return self.reply(401, {"error": {"message": "invalid synthetic token"}})
        session_id = self.headers.get("X-Session-ID")
        state["events"].append(
            {"method": self.command, "path": path, "body": body, "session": session_id}
        )
        if state["offline"]:
            return self.reply(503, {"error": {"message": "Synthetic API offline"}})
        if path == "/v1/sessions" and self.command == "POST":
            session_id = "synthetic-session-" + str(len(state["sessions"]) + 1)
            credential = "synthetic-credential-" + str(len(state["sessions"]) + 1)
            state["sessions"][session_id] = credential
            return self.reply(
                201,
                {
                    "session_id": session_id,
                    "session_credential": credential,
                    "expires_in_seconds": 3600,
                },
            )
        if (
            session_id in state["expired_sessions"]
            or session_id not in state["sessions"]
            or self.headers.get("X-Session-Credential") != state["sessions"][session_id]
        ):
            return self.reply(
                403,
                {
                    "error": {
                        "code": "invalid_session_credential",
                        "message": "invalid synthetic session",
                    }
                },
            )
        if path == "/v1/repositories":
            return self.reply(
                200,
                {
                    "repositories": [
                        {
                            "id": "fixture",
                            "label": "Synthetic repository",
                            "available": True,
                            "index": {
                                "state": "ready",
                                "current": True,
                                "generation": str(state["generation"]),
                            },
                        }
                    ]
                },
            )
        if path == "/v1/models":
            return self.reply(
                200, {"configured": ["fixture-model"], "installed": ["fixture-model"]}
            )
        if path == "/v1/index-build-status":
            return self.reply(200, {"index_build_active": False})
        if path == "/v1/mermaid-renders" and self.command == "POST":
            if body != {"source": DIAGRAM_SOURCE}:
                return self.reply(400, {"error": {"message": "unexpected synthetic source"}})
            state["mermaid_attempts"] += 1
            if state["mermaid_attempts"] == 1:
                return self.reply(503, {"error": {"message": "synthetic preview failure"}})
            png = synthetic_png()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(png)))
            self.end_headers()
            self.wfile.write(png)
            return
        if path == "/v1/answer-jobs" and self.command == "POST":
            job_id = "answer-" + str(len(state["jobs"]) + 1)
            job = {"id": job_id, "operation": "answer", "state": "running"}
            if "cancel" in body["question"].lower():
                job["progress"] = {"phase": "Retrieval", "elapsed": 2.7}
            if "cancel" not in body["question"].lower():
                job["state"] = "success"
                job["result"] = {
                    "answer": "Synthetic answer proves citation [1].",
                    "attribution": {
                        "question": body["question"],
                        "model": body["model"],
                        "method": body["method"],
                        "repository_scope": body["repository_scope"],
                    },
                    "warnings": [],
                    "sources": [
                        {
                            "repository": "Synthetic repository",
                            "path": "fixture.py",
                            "start_line": 12,
                            "end_line": 14,
                            "excerpt": (
                                "Synthetic diagram source:\n```mermaid\n" + DIAGRAM_SOURCE + "\n```"
                                if body["question"] == "Show the synthetic diagram"
                                else "Synthetic excerpt for citation verification."
                            ),
                        }
                    ],
                    "incomplete_source_numbers": [],
                    "details": {},
                    "evidence_numbers": [1],
                    "timings": {},
                }
            state["jobs"][job_id] = job
            return self.reply(202, job)
        if path == "/v1/repositories/fixture/index-jobs" and self.command == "POST":
            job = {"id": "index-1", "operation": "index-build", "state": "success"}
            state["generation"] += 1
            state["jobs"][job["id"]] = job
            return self.reply(202, job)
        if path.startswith("/v1/jobs/"):
            parts = path.split("/")
            job = state["jobs"].get(parts[3])
            if job is None:
                return self.reply(404, {"error": {"message": "unknown job"}})
            if len(parts) == 5 and parts[4] == "cancel" and self.command == "POST":
                job["state"] = "cancelled"
            return self.reply(200, job)
        return self.reply(404, {"error": {"message": "unexpected fixture request"}})

    do_GET = handle_request
    do_POST = handle_request


ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
