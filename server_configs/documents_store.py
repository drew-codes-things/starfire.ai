from __future__ import annotations

import codecs
import json
import logging
import os
import re
import unicodedata
import uuid
from dataclasses import asdict, dataclass

import citations
import embeddings as embeddings_module
import lexical_search
from atomic_io import (atomic_write_json, holds_file_lock, json_from_store, make_folder, open_new_file,
                       set_aside_unreadable)
from model_endpoints import local_backend_url

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200
FILES_DIR = "document_files"

logger = logging.getLogger(__name__)

_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")

def _pieces_no_longer_than(chunk_size: int, sentences: list[str]) -> list[str]:
    return [sentence[start:start + chunk_size] for sentence in sentences
            for start in range(0, len(sentence), chunk_size)]

def split_into_chunks(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    sentences = _pieces_no_longer_than(chunk_size, [s.strip() for s in _SENTENCE_RE.split(text) if s.strip()])
    if not sentences:
        return []

    chunks: list[str] = []
    current = ""
    for sentence in sentences:
        candidate = (current + " " + sentence).strip() if current else sentence
        if len(candidate) > chunk_size and current:
            chunks.append(current)
            tail = current[-overlap:] if overlap < len(current) else current
            current = (tail + " " + sentence).strip()
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks

MAX_PDF_PAGES = 2000
NO_TEXT_IN_THE_FILE = "no extractable text in this file"

def is_pdf(filename: str) -> bool:
    return os.path.splitext(filename)[1].lower() == ".pdf"

def _page_text(page) -> str:
    plain = page.extract_text() or ""
    try:
        laid_out = page.extract_text(extraction_mode="layout") or ""
    except Exception as error:
        logger.debug("a PDF page could not be laid out, so its paragraph gaps are not marked: %s", error)
        return plain
    return citations.with_paragraph_gaps(plain, laid_out)

UNREADABLE_PDF = "that PDF cannot be read"
UNREADABLE_FILE = "starfire can only read text and PDF files here"
BYTE_ORDER_MARKS = ((codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
                    (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16"))
UNMARKED_WIDE_ENCODINGS = ("utf-32-le", "utf-32-be", "utf-16-le", "utf-16-be")
JUDGED_BYTES = 65536
A_FEW = 2
STRAY_SHARE = 0.1
WIDE_STRAY_SHARE = 0.02
NEVER_IN_TEXT = frozenset({"Cc", "Cn", "Co", "Cs"})
UNDECODABLE = "\ufffd"

def _stray_characters(text: str) -> int:
    return sum(char == UNDECODABLE or (unicodedata.category(char) in NEVER_IN_TEXT and not char.isspace())
               for char in text)

def _is_mostly_text(text: str, stray_share: float) -> bool:
    return _stray_characters(text) <= max(A_FEW, stray_share * len(text))

def _unmarked_wide_encoding(sample: bytes) -> str | None:
    ascii_characters = {}
    for encoding in UNMARKED_WIDE_ENCODINGS:
        text = sample.decode(encoding, errors="replace")
        if _stray_characters(text) <= WIDE_STRAY_SHARE * len(text):
            ascii_characters[encoding] = sum(map(str.isascii, text))
    likeliest = max(ascii_characters, key=ascii_characters.get, default=None)
    return likeliest if likeliest and ascii_characters[likeliest] else None

def _text_encoding(raw: bytes) -> str | None:
    marked = next((encoding for mark, encoding in BYTE_ORDER_MARKS if raw.startswith(mark)), None)
    sample = raw[:JUDGED_BYTES]
    if marked:
        return marked if _is_mostly_text(sample.decode(marked, errors="replace"), WIDE_STRAY_SHARE) else None
    if b"\0" not in raw or _is_mostly_text(sample.decode("utf-8", errors="replace"), STRAY_SHARE):
        return "utf-8"
    return _unmarked_wide_encoding(sample)

def extract_pages(filename: str, raw: bytes) -> list[str]:
    if is_pdf(filename):
        from pypdf import PdfReader
        from io import BytesIO
        from pypdf.errors import PyPdfError
        try:
            reader = PdfReader(BytesIO(raw))
            if len(reader.pages) > MAX_PDF_PAGES:
                raise ValueError(f"that PDF has more than {MAX_PDF_PAGES} pages")
            return [_page_text(page) for page in reader.pages]
        except PyPdfError as error:
            raise ValueError(UNREADABLE_PDF) from error
    encoding = _text_encoding(raw)
    if encoding is None:
        raise ValueError(UNREADABLE_FILE)
    return [raw.decode(encoding, errors="replace").replace("\0", "")]

@dataclass
class DocumentChunk:
    id: str
    document_id: str
    text: str
    chunk_index: int
    embedding: list[float] | None = None
    start: int | None = None
    end: int | None = None

@dataclass
class Document:
    id: str
    filename: str
    added: str
    chunk_count: int

class DocumentStore:
    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, "documents.json")
        self.files = os.path.join(data_dir, FILES_DIR)

    def _text_path(self, document_id: str) -> str:
        return os.path.join(self.files, f"{document_id}.json")

    def _pdf_path(self, document_id: str) -> str:
        return os.path.join(self.files, f"{document_id}.pdf")

    def _keep_original(self, document_id: str, filename: str, raw: bytes, text: str, pages: list[int]) -> None:
        make_folder(self.files)
        atomic_write_json(self._text_path(document_id), {"text": text, "pages": pages})
        if is_pdf(filename):
            with open_new_file(self._pdf_path(document_id)) as out:
                out.write(raw)

    def _remove_original(self, document_id: str) -> None:
        for path in (self._text_path(document_id), self._pdf_path(document_id)):
            if os.path.isfile(path):
                os.remove(path)

    def _known(self, document_id: str) -> dict | None:
        return next((d for d in self._load_raw()["documents"] if d["id"] == document_id), None)

    def reading(self, document_id: str) -> dict | None:
        doc = self._known(document_id)
        if not doc:
            return None
        held = {"filename": doc["filename"], "text": None, "pages": [], "pdf": False}
        try:
            kept = json_from_store(self._text_path(document_id))
        except (OSError, ValueError):
            return held
        return {**held, "text": kept["text"], "pages": kept["pages"],
                "pdf": os.path.isfile(self._pdf_path(document_id))}

    def pdf_path(self, document_id: str) -> str | None:
        if not self._known(document_id):
            return None
        path = self._pdf_path(document_id)
        return path if os.path.isfile(path) else None

    def _start_again_without(self, reason: str) -> dict:
        aside = set_aside_unreadable(self.path)
        logger.error("documents file could not be read because %s; moved it to %s and starting empty", reason, aside)
        return {"documents": [], "chunks": []}

    def _load_raw(self) -> dict:
        if not os.path.exists(self.path):
            return {"documents": [], "chunks": []}
        try:
            raw = json_from_store(self.path)
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            return self._start_again_without(f"it is not valid JSON ({e})")
        if not isinstance(raw, dict):
            return self._start_again_without(f"it holds a {type(raw).__name__}, not an object")
        return {"documents": raw.get("documents", []), "chunks": raw.get("chunks", [])}

    def _save_raw(self, data: dict) -> None:
        atomic_write_json(self.path, data)

    def list(self) -> list[Document]:
        raw = self._load_raw()
        return [Document(**d) for d in raw["documents"]]

    def stored_bytes(self) -> int:
        kept = sum(entry.stat().st_size for entry in os.scandir(self.files)) if os.path.isdir(self.files) else 0
        return kept + (os.path.getsize(self.path) if os.path.exists(self.path) else 0)

    @holds_file_lock()
    def add(self, filename: str, raw_bytes: bytes) -> Document:
        pages = extract_pages(filename, raw_bytes)
        text = "\n\n".join(pages)
        page_starts = [sum(len(page) + 2 for page in pages[:i]) for i in range(len(pages))]
        pieces = split_into_chunks(text)
        if not pieces:
            raise ValueError(NO_TEXT_IN_THE_FILE)

        from datetime import datetime, timezone
        data = self._load_raw()
        doc = Document(id=uuid.uuid4().hex[:12], filename=filename,
                        added=datetime.now(timezone.utc).isoformat(), chunk_count=len(pieces))
        data["documents"].append(asdict(doc))
        spans = citations.chunk_spans(text, pieces, CHUNK_OVERLAP)
        for i, (piece, (start, end)) in enumerate(zip(pieces, spans)):
            chunk = DocumentChunk(id=uuid.uuid4().hex[:12], document_id=doc.id, text=piece, chunk_index=i,
                                  start=start, end=end)
            data["chunks"].append(asdict(chunk))
        try:
            self._keep_original(doc.id, filename, raw_bytes, text, page_starts)
            self._save_raw(data)
        except BaseException:
            self._remove_original(doc.id)
            raise
        return doc

    @holds_file_lock()
    def delete(self, document_id: str) -> bool:
        data = self._load_raw()
        remaining_docs = [d for d in data["documents"] if d["id"] != document_id]
        if len(remaining_docs) == len(data["documents"]):
            return False
        data["documents"] = remaining_docs
        data["chunks"] = [c for c in data["chunks"] if c["document_id"] != document_id]
        self._remove_original(document_id)
        self._save_raw(data)
        return True

    def full_text(self, document_id: str) -> tuple[str, str] | None:
        data = self._load_raw()
        doc = next((d for d in data["documents"] if d["id"] == document_id), None)
        if not doc:
            return None
        chunks = sorted((c for c in data["chunks"] if c["document_id"] == document_id),
                        key=lambda c: c["chunk_index"])
        parts: list[str] = []
        previous = ""
        for chunk in chunks:
            text = chunk["text"]
            overlap = previous[-CHUNK_OVERLAP:].strip() if previous else ""
            if overlap and text.startswith(overlap):
                text = text[len(overlap):].lstrip()
            parts.append(text)
            previous = chunk["text"]
        return doc["filename"], " ".join(p for p in parts if p)

    async def search(self, query: str, k: int = 5) -> list[dict]:
        data = self._load_raw()
        chunks = data["chunks"]
        lexical_scores = {
            c["id"]: lexical_search.score(lexical_search.tokenize(query), lexical_search.tokenize(c["text"]))
            for c in chunks
        }
        ranked_ids = await self._rank_chunks(query, chunks, lexical_scores)

        by_id = {c["id"]: c for c in chunks}
        doc_names = {d["id"]: d["filename"] for d in data["documents"]}
        return [
            {"text": by_id[i]["text"], "document_id": by_id[i]["document_id"],
             "filename": doc_names.get(by_id[i]["document_id"], "unknown"),
             "start": by_id[i].get("start"), "end": by_id[i].get("end")}
            for i in ranked_ids[:k] if i in by_id
        ]

    async def _rank_chunks(self, query: str, chunks: list[dict], lexical_scores: dict[str, float]) -> list[str]:
        lexical_ranked = [i for i, s in sorted(lexical_scores.items(), key=lambda p: p[1], reverse=True)
                            if s >= 0.03]

        ollama_url = local_backend_url()
        if not ollama_url or not chunks:
            return lexical_ranked

        query_vec = await embeddings_module.embed(query, ollama_url)
        if not query_vec:
            return lexical_ranked
        new_vectors = await self._ensure_embeddings(chunks, ollama_url)
        if new_vectors:
            self._store_embeddings(new_vectors)

        semantic_scores = {
            c["id"]: embeddings_module.cosine_similarity(query_vec, c["embedding"])
            for c in chunks if c.get("embedding")
        }
        if not semantic_scores:
            return lexical_ranked
        blended = embeddings_module.blend_scores(lexical_scores, semantic_scores)
        return [i for i, _ in sorted(blended.items(), key=lambda p: p[1], reverse=True)]

    @staticmethod
    async def _ensure_embeddings(chunks: list[dict], ollama_url: str) -> dict[str, list[float]]:
        new_vectors = {}
        for chunk in chunks:
            if chunk.get("embedding"):
                continue
            vector = await embeddings_module.embed(chunk["text"], ollama_url)
            if vector:
                chunk["embedding"] = vector
                new_vectors[chunk["id"]] = vector
        return new_vectors

    @holds_file_lock()
    def _store_embeddings(self, vectors: dict[str, list[float]]) -> None:
        data = self._load_raw()
        changed = False
        for chunk in data["chunks"]:
            if chunk["id"] in vectors:
                chunk["embedding"] = vectors[chunk["id"]]
                changed = True
        if changed:
            self._save_raw(data)
