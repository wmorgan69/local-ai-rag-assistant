import subprocess

import pytest


@pytest.fixture
def repository(tmp_path):
    root = tmp_path / "repository"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / ".gitignore").write_text("ignored/\n*.secret\n", encoding="utf-8")
    (root / "README.md").write_text("MQTT telemetry and HTTP polling.\n", encoding="utf-8")
    (root / "module.cs").write_text("Controller handles lighting.\n", encoding="utf-8")
    (root / ".env").write_text("SECRET=private\n", encoding="utf-8")
    (root / "ignored").mkdir()
    (root / "ignored" / "hidden.md").write_text("ignored", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    return root


class FakeEmbeddings:
    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text):
        text = text.lower()
        return [1.0, float("mqtt" in text), float("controller" in text)]


@pytest.fixture
def fake_embeddings():
    return FakeEmbeddings()
