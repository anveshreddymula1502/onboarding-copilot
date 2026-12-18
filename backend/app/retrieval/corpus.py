"""Loads the synthetic corpus: front-matter metadata plus one chunk per ``##`` section."""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.S)
_REQUIRED_KEYS = ("doc_id", "title", "version", "source", "access", "topics")


class CorpusError(ValueError):
    pass


@dataclass(frozen=True)
class Document:
    doc_id: str
    title: str
    version: str
    source: str
    access: str
    topics: frozenset[str]
    body: str


@dataclass(frozen=True)
class Chunk:
    chunk_id: str  # "<doc_id>@<version>#<n>": stable for a given document version
    doc_id: str
    doc_version: str
    title: str
    section: str
    text: str
    topics: frozenset[str]
    access: str


def parse_document(text: str, origin: str) -> Document | None:
    """Return None for files without front matter (e.g. README.md)."""
    match = _FRONT_MATTER.match(text.replace("\r\n", "\n"))
    if match is None:
        return None
    meta: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if not sep:
            raise CorpusError(f"{origin}: malformed front matter line {line!r}")
        meta[key.strip()] = value.strip()
    missing = [k for k in _REQUIRED_KEYS if not meta.get(k)]
    if missing:
        raise CorpusError(f"{origin}: missing front matter keys {missing}")
    return Document(
        doc_id=meta["doc_id"],
        title=meta["title"],
        version=meta["version"],
        source=meta["source"],
        access=meta["access"],
        topics=frozenset(t.strip() for t in meta["topics"].split(",") if t.strip()),
        body=match.group(2),
    )


def chunk_document(doc: Document) -> list[Chunk]:
    chunks = []
    for n, section in enumerate(re.split(r"^## ", doc.body, flags=re.M)[1:], start=1):
        heading, _, text = section.partition("\n")
        chunks.append(
            Chunk(
                chunk_id=f"{doc.doc_id}@{doc.version}#{n}",
                doc_id=doc.doc_id,
                doc_version=doc.version,
                title=doc.title,
                section=heading.strip(),
                text=" ".join(text.split()),
                topics=doc.topics,
                access=doc.access,
            )
        )
    return chunks


@dataclass(frozen=True)
class Corpus:
    documents: tuple[Document, ...]
    chunks: tuple[Chunk, ...]
    version: str  # content hash over all documents: changes whenever any document changes

    @property
    def document_versions(self) -> dict[str, str]:
        return {d.doc_id: d.version for d in self.documents}


def load_corpus(directory: Path) -> Corpus:
    documents: list[Document] = []
    digest = hashlib.sha256()
    for path in sorted(directory.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        doc = parse_document(text, path.name)
        if doc is None:
            continue
        if any(d.doc_id == doc.doc_id for d in documents):
            raise CorpusError(f"{path.name}: duplicate doc_id {doc.doc_id!r}")
        documents.append(doc)
        digest.update(text.replace("\r\n", "\n").encode())
    if not documents:
        raise CorpusError(f"No documents found in {directory}")
    chunks = tuple(c for d in documents for c in chunk_document(d))
    return Corpus(tuple(documents), chunks, f"corpus-{digest.hexdigest()[:12]}")
