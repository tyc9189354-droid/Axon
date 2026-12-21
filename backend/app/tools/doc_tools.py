"""Bounded local parsing, safe public web reads, and lazy CPU retrieval.

Web content is untrusted data. The HTTP client pins a validated public IP,
validates TLS against the original hostname and never follows redirects.
It does not execute website scripts or fetch subresources.
"""
from __future__ import annotations

import asyncio
import http.client
import ipaddress
import math
import os
import re
import socket
import ssl
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable
from urllib.parse import urlsplit
from uuid import uuid4

from app.security import resolve_workspace_path

MAX_BYTES = 10 * 1024 * 1024
MAX_WEB_BYTES = 2 * 1024 * 1024
MAX_TEXT = 96_000
MAX_PAGES = 256
MAX_CHUNKS = 256
CHUNK_CHARS = 384
CHUNK_OVERLAP = 48
MAX_SOURCES = 4
RESULT_LIMIT = 6
EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


class DocumentError(ValueError):
    """Public errors intentionally do not expose file paths or source text."""


class RetrievalUnavailable(DocumentError):
    """A local model/index is unavailable; caller may use lexical retrieval."""


@dataclass(frozen=True)
class Chunk:
    source: int
    offset: int
    text: str


class _HTMLText(HTMLParser):
    _skip = {"script", "style", "noscript", "template", "svg", "head", "iframe", "object"}
    _blocks = {"p", "br", "h1", "h2", "h3", "h4", "div", "li", "tr", "article", "section", "main", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ignored: list[str] = []
        self.parts: list[str] = []
        self.length = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._skip:
            self.ignored.append(tag)
        elif not self.ignored and tag in self._blocks:
            self.handle_data("\n")

    def handle_endtag(self, tag):
        if self.ignored and self.ignored[-1] == tag:
            self.ignored.pop()
        elif not self.ignored and tag in self._blocks:
            self.handle_data("\n")

    def handle_data(self, data):
        if self.ignored or self.length >= MAX_TEXT:
            return
        part = data[:MAX_TEXT - self.length]
        self.parts.append(part)
        self.length += len(part)


def normalize_text(raw: str) -> str:
    return re.sub(r"\s+", " ", raw).strip()[:MAX_TEXT]


def html_text(raw: str) -> str:
    parser = _HTMLText()
    try:
        parser.feed(raw)
        parser.close()
    except (ValueError, AssertionError, RecursionError):
        raise DocumentError("Could not parse HTML source.") from None
    return normalize_text("".join(parser.parts))


def pdf_text(data: bytes) -> str:
    try:
        import pymupdf

        parts: list[str] = []
        remaining = MAX_TEXT
        with pymupdf.open(stream=data, filetype="pdf") as document:
            if document.needs_pass:
                raise DocumentError("Encrypted PDFs are not supported.")
            for page_number in range(min(document.page_count, MAX_PAGES)):
                if remaining <= 0:
                    break
                text = document.load_page(page_number).get_text()[:remaining]
                parts.append(text)
                remaining -= len(text)
        return normalize_text(" ".join(parts))
    except DocumentError:
        raise
    except ImportError:
        raise DocumentError("PDF parser is unavailable.") from None
    except Exception:
        raise DocumentError("Could not extract PDF text.") from None


def _documents_dir(root: Path, *, create: bool) -> Path:
    path = resolve_workspace_path(root, "documents")
    # Do not allow an in-workspace symlink to redirect into another namespace.
    if path != root.resolve() / "documents":
        raise DocumentError("Documents directory must not be a redirected path.")
    if create:
        path.mkdir(exist_ok=True)
    if not path.is_dir():
        raise DocumentError("Documents directory is unavailable.")
    return path


def read_attachment(root: Path, rel_path: str) -> str:
    """User-supplied workspace document only; never read from projects or DBs."""
    if not isinstance(rel_path, str) or not rel_path.startswith("documents/"):
        raise DocumentError("Reader attachments must be under documents/.")
    try:
        doc_root = _documents_dir(root, create=False)
        path = resolve_workspace_path(root, rel_path, require_exists=True)
        if not path.is_relative_to(doc_root) or not path.is_file() or path.stat().st_nlink != 1:
            raise DocumentError("Attachment is not an eligible document file.")
        if path.suffix.lower() not in {".pdf", ".html", ".htm", ".txt", ".md"}:
            raise DocumentError("Unsupported document format.")
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise DocumentError("Attachment exceeds the document size limit.")
        ext = path.suffix.lower()
        if ext == ".pdf":
            return pdf_text(data)
        text = data.decode("utf-8-sig", errors="replace")
        return html_text(text) if ext in {".html", ".htm"} else normalize_text(text)
    except DocumentError:
        raise
    except (OSError, ValueError):
        raise DocumentError("Attachment could not be accessed safely.") from None


def _public_ip(value: str):
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        raise DocumentError("Web source has an invalid address.") from None
    # Reject non-public, multicast, reserved and special IPv6 transition addresses.
    if (
        not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_link_local
        or (ip.version == 6 and (
            ip.ipv4_mapped is not None or ip.sixtofour is not None or ip.teredo is not None
            or ip in ipaddress.ip_network("64:ff9b::/96") or ip in ipaddress.ip_network("64:ff9b:1::/48")
        ))
    ):
        raise DocumentError("Web source is not a public address.")
    return ip


def _validated_url(url: str):
    if not isinstance(url, str) or not 1 <= len(url) <= 2048 or any(ord(c) <= 32 or ord(c) >= 127 for c in url):
        raise DocumentError("Use an explicit ASCII public HTTP(S) URL.")
    if "\\" in url:
        raise DocumentError("Invalid web URL.")
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except (ValueError, UnicodeError):
        raise DocumentError("Invalid web URL.") from None
    if (
        parts.scheme not in ("http", "https") or not host
        or parts.username is not None or parts.password is not None
        or port != (443 if parts.scheme == "https" else 80)
        or parts.fragment or "%" in host
        or host.endswith(".") or not re.fullmatch(r"[a-zA-Z0-9.:-]+", host)
    ):
        raise DocumentError("Web URL must be HTTP(S), without credentials, fragments or custom ports.")
    return parts, host, port


def _pinned_address(host: str, port: int) -> str:
    try:
        records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise DocumentError("Web hostname could not be resolved.") from None
    if not records:
        raise DocumentError("Web hostname could not be resolved.")
    # Reject mixed public/private answers rather than opportunistically choosing
    # one. DNS is never consulted again for the connection.
    ips = [_public_ip(record[4][0]) for record in records]
    return str(ips[0])


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host, port, address, *, tls):
        super().__init__(host, port, timeout=8)
        self.address = address
        self.tls = tls

    def connect(self):
        sock = socket.create_connection((self.address, self.port), timeout=self.timeout)
        try:
            self.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.host) if self.tls else sock
        except BaseException:
            sock.close()
            raise


def fetch_public_html(url: str) -> str:
    parts, host, port = _validated_url(url)
    address = _pinned_address(host, port)
    conn = _PinnedHTTPConnection(host, port, address, tls=parts.scheme == "https")
    deadline = time.monotonic() + 20
    try:
        target = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        conn.request("GET", target, headers={
            "User-Agent": "AxonReader/1.0", "Accept": "text/html, text/plain", "Accept-Encoding": "identity",
            "Connection": "close",
        })
        with conn.getresponse() as response:
            if response.status != 200:
                # Redirects are deliberately not followed.
                raise DocumentError("Web source did not return an allowed successful response.")
            content_type = response.headers.get_content_type()
            if content_type not in {"text/html", "application/xhtml+xml", "text/plain"}:
                raise DocumentError("Web source is not an HTML or text document.")
            if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                raise DocumentError("Compressed web responses are not accepted.")
            declared = response.headers.get("Content-Length")
            if declared is not None and (not declared.isdecimal() or int(declared) > MAX_WEB_BYTES):
                raise DocumentError("Web response exceeds the document size limit.")
            data = bytearray()
            while len(data) <= MAX_WEB_BYTES:
                if time.monotonic() > deadline:
                    raise DocumentError("Web response exceeded the time limit.")
                chunk = response.read1(min(65536, MAX_WEB_BYTES + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
            if len(data) > MAX_WEB_BYTES:
                raise DocumentError("Web response exceeds the document size limit.")
            encoding = response.headers.get_content_charset() or "utf-8"
            try:
                raw = data.decode(encoding, errors="replace")
            except LookupError:
                raw = data.decode("utf-8", errors="replace")
            return normalize_text(raw) if content_type == "text/plain" else html_text(raw)
    except DocumentError:
        raise
    except (OSError, http.client.HTTPException, ValueError, UnicodeError):
        raise DocumentError("Public web source could not be read.") from None
    finally:
        conn.close()


def chunk_sources(texts: Iterable[str]) -> list[Chunk]:
    # Round-robin sources so an unusually large first file cannot monopolize
    # the entire run's bounded indexing budget.
    queues = []
    for index, text in enumerate(texts, start=1):
        queues.append(iter([Chunk(index, offset, text[offset:offset + CHUNK_CHARS])
                            for offset in range(0, len(text), CHUNK_CHARS - CHUNK_OVERLAP)]))
    result = []
    while queues and len(result) < MAX_CHUNKS:
        remainder = []
        for queue in queues:
            chunk = next(queue, None)
            if chunk is not None:
                result.append(chunk)
                remainder.append(queue)
                if len(result) >= MAX_CHUNKS:
                    break
        queues = remainder
    return result


def _terms(text: str) -> set[str]:
    words = re.findall(r"[\w]+", text.casefold())
    # CJK queries without spaces also get adjacent bigrams.
    result = set(words)
    for word in words:
        if any("\u3400" <= c <= "\u9fff" for c in word):
            result.update(word[i:i + 2] for i in range(len(word) - 1))
    return result


def lexical_search(chunks: list[Chunk], query: str, *, limit: int = RESULT_LIMIT) -> list[Chunk]:
    terms = _terms(query)
    return sorted(chunks, key=lambda c: (-len(_terms(c.text) & terms), c.source, c.offset))[:limit]


class FastEmbedder:
    """CPU-only model is initialized only at first actual embedding request."""

    def __init__(self, cache_dir: Path):
        self.cache_dir = cache_dir
        self._model = None

    def _get(self):
        if self._model is None:
            local_only = os.environ.get("AXON_EMBED_ALLOW_DOWNLOAD") != "1"
            # With an empty explicit cache no local model can be loaded. Avoid
            # expensive native imports/initialization on first offline launch.
            # Existing nonempty caches continue through FastEmbed's validation.
            if local_only and (not self.cache_dir.is_dir() or not any(self.cache_dir.iterdir())):
                raise RetrievalUnavailable("Local embedding model is not cached.")
            from fastembed import TextEmbedding

            self._model = TextEmbedding(
                model_name=EMBEDDING_MODEL, cache_dir=str(self.cache_dir),
                providers=["CPUExecutionProvider"], cuda=False, threads=2,
                local_files_only=local_only,
            )
        return self._model

    def passages(self, texts: list[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self._get().passage_embed(texts)]

    def query(self, query: str) -> list[float]:
        return next(iter(self._get().query_embed(query))).tolist()


class LanceReaderStore:
    """Embedded per-run tables; all creation and retrieval are serialized.

    Keep private indexed text under a reserved internal directory, never expose
    it through the file-stream endpoint. No existing table is overwritten.
    """

    def __init__(self, path: Path):
        self.path = path
        self._lock = asyncio.Lock()

    def _search(self, chunks: list[Chunk], vectors: list[list[float]], query: list[float]) -> list[Chunk]:
        import lancedb
        import pyarrow as pa

        dimension = len(query)
        if not dimension or not all(math.isfinite(x) for x in query) or len(vectors) != len(chunks):
            raise RetrievalUnavailable("Invalid local embedding output.")
        if any(len(v) != dimension or not all(math.isfinite(x) for x in v) for v in vectors):
            raise RetrievalUnavailable("Invalid local embedding output.")
        schema = pa.schema([
            pa.field("source", pa.int64()), pa.field("offset", pa.int64()),
            pa.field("text", pa.string()), pa.field("vector", pa.list_(pa.float32(), dimension)),
        ])
        data = [{"source": c.source, "offset": c.offset, "text": c.text, "vector": v} for c, v in zip(chunks, vectors)]
        db = lancedb.connect(str(self.path))
        table = db.create_table("reader_" + uuid4().hex, data=data, schema=schema, mode="create")
        rows = table.search(query).metric("cosine").limit(RESULT_LIMIT).to_list()
        return [Chunk(row["source"], row["offset"], row["text"]) for row in rows]

    async def search(self, chunks: list[Chunk], vectors: list[list[float]], query: list[float]) -> list[Chunk]:
        async with self._lock:
            # to_thread cannot stop an in-flight write on cancellation. Wait
            # under the same lock before propagating to prevent concurrent IO.
            task = asyncio.create_task(asyncio.to_thread(self._search, chunks, vectors, query))
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                await asyncio.gather(task, return_exceptions=True)
                raise


def _internal_dir(root: Path) -> Path:
    directory = resolve_workspace_path(root, ".axon-reader")
    if directory != root.resolve() / ".axon-reader":
        raise DocumentError("Internal Reader directory is not eligible.")
    directory.mkdir(exist_ok=True)
    for child in ("vectors", "model-cache"):
        path = resolve_workspace_path(root, f".axon-reader/{child}")
        if path != directory / child:
            raise DocumentError("Internal Reader directory is not eligible.")
        path.mkdir(exist_ok=True)
    return directory


def write_brief(root: Path, text: str) -> str:
    doc_root = _documents_dir(root, create=True)
    name = "reader-" + uuid4().hex + ".md"
    path = doc_root / name
    # Exclusive create is atomic. Existing files are never overwritten.
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    return f"documents/{name}"
