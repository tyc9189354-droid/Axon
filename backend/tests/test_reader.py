from __future__ import annotations

import asyncio
from email.message import Message
import socket
from pathlib import Path

import pytest

from app.agents.reader import ReaderService, explicit_url
from app.tools import doc_tools as docs


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "workspace"
    (root / "documents").mkdir(parents=True)
    return root


class DeterministicEmbedder:
    def passages(self, texts):
        return [self.query(text) for text in texts]

    def query(self, text):
        return [1., .1] if "banana" in text.casefold() else [.1, 1.]


class BrokenEmbedder:
    def passages(self, texts):
        raise ValueError("embedding unavailable")


def state(*, attachments=None, prompt="Please summarize", mode="gemini_only", task="banana"):
    return {
        "thread_id": "123", "attachments": attachments or [], "prompt": prompt,
        "current_task": task, "mode": mode,
    }


def test_extract_pdf_real(workspace):
    import pymupdf
    path = workspace / "documents" / "sample.pdf"
    with pymupdf.open() as document:
        document.new_page().insert_text((50, 50), "banana is a fruit")
        document.save(path)
    assert "banana is a fruit" in docs.read_attachment(workspace, "documents/sample.pdf")


def test_html_ignores_active_content(workspace):
    path = workspace / "documents" / "sample.html"
    path.write_text("<head><title>ignore me</title></head><h1>Fruit</h1><script>secret</script><p>banana &amp; apple</p><iframe src='http://127.0.0.1/'>bad</iframe>", encoding="utf-8")
    result = docs.read_attachment(workspace, "documents/sample.html")
    assert result == "Fruit banana & apple"


@pytest.mark.parametrize("path", ["../outside.txt", "projects/a.txt", "documents/../outside.txt", "documents/C:/x.txt", "documents/evil.exe", "documents/missing.txt"])
def test_reject_unsafe_or_missing_attachments(workspace, path):
    with pytest.raises(docs.DocumentError):
        docs.read_attachment(workspace, path)


def test_reject_symlink_outside_documents(workspace):
    path = workspace / "projects"
    path.mkdir()
    secret = path / "secret.txt"
    secret.write_text("secret")
    link = workspace / "documents" / "link.txt"
    try:
        link.symlink_to(secret)
    except OSError:
        pytest.skip("host cannot create symlinks")
    with pytest.raises(docs.DocumentError):
        docs.read_attachment(workspace, "documents/link.txt")


def test_reject_size_bound(workspace, monkeypatch):
    path = workspace / "documents" / "sample.txt"
    path.write_text("a" * 17)
    monkeypatch.setattr(docs, "MAX_BYTES", 16)
    with pytest.raises(docs.DocumentError):
        docs.read_attachment(workspace, "documents/sample.txt")


def test_chunk_sources_isolated_and_relevant():
    chunks = docs.chunk_sources(["x" * 500, "banana 果實" * 70])
    assert chunks[0].source == 1
    assert chunks[1].source == 2
    assert chunks[0].text == "x" * docs.CHUNK_CHARS
    assert docs.lexical_search(chunks, "banana", limit=1)[0].source == 2
    assert docs.lexical_search(chunks, "果實", limit=1)[0].source == 2


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "http://user:pass@example.org/", "http://example.org:8080/",
    "http://example.org/#fragment", "http://[fe80::1%eth0]/", "http://example.org/\r\n",
    "http://example.org\\@evil.test/", "https://example.org./",
])
def test_invalid_url(url):
    with pytest.raises(docs.DocumentError):
        docs._validated_url(url)


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.1", "169.254.169.254", "192.168.1.1", "::1", "::ffff:8.8.8.8", "224.1.1.1", "100.64.0.1", "64:ff9b::a00:1", "64:ff9b:1::a00:1"])
def test_ssrf_public_ip(ip):
    with pytest.raises(docs.DocumentError):
        docs._public_ip(ip)


def test_dns_mixed_private_answer_rejected(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443)),
    ])
    with pytest.raises(docs.DocumentError):
        docs._pinned_address("example.org", 443)


class FakeResponse:
    def __init__(self, status=200, data=b"<h1>banana</h1>", content_type="text/html"):
        self.status = status
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        self.content = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read1(self, n):
        result, self.content = self.content[:n], self.content[n:]
        return result


def fake_http(monkeypatch, response):
    events = []
    monkeypatch.setattr(docs, "_pinned_address", lambda host, port: "93.184.216.34")
    class Fake:
        def __init__(self, host, port, address, *, tls):
            events.append((host, port, address, tls))
        def request(self, method, target, headers):
            events.append((method, target, headers))
        def getresponse(self):
            return response
        def close(self):
            events.append("closed")
    monkeypatch.setattr(docs, "_PinnedHTTPConnection", Fake)
    return events


def test_web_uses_pinned_host_and_static_parser(monkeypatch):
    events = fake_http(monkeypatch, FakeResponse())
    assert docs.fetch_public_html("https://example.org/a?q=fruit") == "banana"
    assert events[0] == ("example.org", 443, "93.184.216.34", True)
    assert events[1][0:2] == ("GET", "/a?q=fruit")
    assert events[1][2]["Accept-Encoding"] == "identity"
    assert events[-1] == "closed"


def test_web_redirect_not_followed(monkeypatch):
    response = FakeResponse(status=302)
    response.headers["Location"] = "http://169.254.169.254/"
    events = fake_http(monkeypatch, response)
    with pytest.raises(docs.DocumentError):
        docs.fetch_public_html("https://example.org/a")
    assert len(events) == 3


def test_web_size_limit(monkeypatch):
    monkeypatch.setattr(docs, "MAX_WEB_BYTES", 10)
    fake_http(monkeypatch, FakeResponse(data=b"x" * 11))
    with pytest.raises(docs.DocumentError):
        docs.fetch_public_html("https://example.org/a")


def test_explicit_url_only():
    assert explicit_url("Ordinary mention https://example.org") is None
    assert explicit_url("/read-url https://example.org\nSummarize") == "https://example.org"
    with pytest.raises(docs.DocumentError):
        explicit_url("/read-url https://example.org https://example.net")


def test_fastembed_constructor_cpu_and_lazy(monkeypatch, workspace):
    import fastembed
    assert docs.EMBEDDING_MODEL in {m["model"] for m in fastembed.TextEmbedding.list_supported_models()}
    calls = []
    monkeypatch.setattr(fastembed, "TextEmbedding", lambda **kwargs: calls.append(kwargs) or object())
    monkeypatch.delenv("AXON_EMBED_ALLOW_DOWNLOAD", raising=False)
    embedder = docs.FastEmbedder(workspace)
    assert calls == []
    embedder._get()
    embedder._get()
    assert len(calls) == 1 and calls[0]["providers"] == ["CPUExecutionProvider"]
    assert calls[0]["cuda"] is False and calls[0]["local_files_only"] is True


def test_fastembed_empty_offline_cache_does_not_initialize_native_model(monkeypatch, tmp_path):
    import fastembed

    def forbidden(**kwargs):
        pytest.fail("empty offline cache must not initialize embedding model")

    monkeypatch.setattr(fastembed, "TextEmbedding", forbidden)
    monkeypatch.setenv("AXON_EMBED_ALLOW_DOWNLOAD", "0")
    cache = tmp_path / "missing-cache"
    with pytest.raises(docs.RetrievalUnavailable):
        docs.FastEmbedder(cache)._get()
    cache.mkdir()
    with pytest.raises(docs.RetrievalUnavailable):
        docs.FastEmbedder(cache)._get()


@pytest.mark.asyncio
async def test_reader_real_lancedb_offline(workspace):
    first = workspace / "documents" / "fruit.txt"
    second = workspace / "documents" / "other.txt"
    first.write_text("banana is a fruit", encoding="utf-8")
    second.write_text("strong red buildings", encoding="utf-8")
    reader = ReaderService(workspace, embedder=DeterministicEmbedder())
    result = await reader.run(state(attachments=["documents/other.txt", "documents/fruit.txt"]))
    assert "local vector retrieval" in result["summary"]
    assert "banana" not in str(result)
    artifact = result["artifacts"][0]
    assert artifact["rel_path"].startswith("documents/reader-")
    text = (workspace / artifact["rel_path"]).read_text(encoding="utf-8")
    assert text.index("banana") < text.index("strong red buildings")
    # Index files persisted by actual LanceDB; no embedding download.
    assert list((workspace / ".axon-reader" / "vectors").glob("*.lance"))


@pytest.mark.asyncio
async def test_reader_local_summary_never_cloud(workspace):
    class Router:
        async def complete(self, messages, **kwargs):
            assert kwargs == {"mode": "local_only", "role": "reader"}
            assert "private text" in messages[-1]["content"]
            class Reply:
                content = "local summary"
            return Reply()
    (workspace / "documents" / "private.md").write_text("private text", encoding="utf-8")
    reader = ReaderService(workspace, Router(), embedder=BrokenEmbedder())
    result = await reader.run(state(attachments=["documents/private.md"], mode="hybrid"))
    assert "private text" not in str(result) and "local summary" not in str(result)
    artifact = workspace / result["artifacts"][0]["rel_path"]
    assert "local summary" in artifact.read_text(encoding="utf-8")
    assert "lexical retrieval" in result["summary"]
    class NeverRouter:
        async def complete(self, *a, **kw):
            raise AssertionError("must not call Gemini for document contents")
    reader.router = NeverRouter()
    result = await reader.run(state(attachments=["documents/private.md"], mode="gemini_only"))
    assert "Extractive brief" in (workspace / result["artifacts"][0]["rel_path"]).read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_reader_concurrent_serialized_lancedb(workspace):
    store = docs.LanceReaderStore(workspace)
    running = 0
    max_running = 0
    import time
    def fake_search(*args):
        nonlocal running, max_running
        running += 1
        max_running = max(max_running, running)
        time.sleep(0.05)
        running -= 1
        return []
    store._search = fake_search
    await asyncio.gather(*(store.search([], [], []) for _ in range(3)))
    assert max_running == 1
