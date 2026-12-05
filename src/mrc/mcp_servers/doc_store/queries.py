"""Read-only query functions for the contract documents (requirements.md section 8.2, CH8).

Plain Python, no MCP dependency, so they can be unit tested directly.
server.py wraps each function as an MCP tool.

Same envelope as the other sources:
    {"source_id", "location", "as_of", "count", "truncated", "rows", "warnings"}  on success
    {"source_id", "error": {"code", "message"}}                                   on failure

Documents are parsed from the files themselves (DOCX via python-docx, PDF via pypdf); there is
no sidecar index. Each document opens with a header block (Contract No, Document, Version,
Effective date, Supersedes). Amendments are linked to the version they amend by that header.

What this server does NOT do: decide which clause "wins" in a dispute. It reports a status per
clause - governing, superseded, or pending (effective after as_of) - using the rule "latest
version in effect on as_of that contains the clause number", and always returns the superseded
text too so the caller can cite both. Reasoning over the text is the agent's job; the Reconciler
resolves conflicts between the contract and other sources.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader

REPO_ROOT = Path(__file__).resolve().parents[4]
DOCS_DIR = Path(os.environ.get("MRC_DOCS_DIR", REPO_ROOT / "data/docs"))
CONFIG_PATH = REPO_ROOT / "configs/world.yaml"

SOURCE_ID = "doc_store"
MAX_ROWS = 100
SNIPPET_CHARS = 240
TABLE_CELL_MAX_CHARS = 12  # a short body line in a PDF clause is probably a table cell

_HEADER_FIELDS = {
    "contract no": "contract_id", "document no": "contract_id", "document": "document", "version": "version",
    "effective date": "effective_date", "supersedes": "supersedes",
}
_HEADER_RE = re.compile(r"^(Contract No|Document No|Document|Version|Effective date|Supersedes):\s*(.+)$", re.I)
# every document belongs to a series with an id (the field is still called contract_id): its prefix says what kind it is
DOC_TYPES = {"CTR": "customer contract", "AGR": "supplier agreement", "ASL": "approved supplier list",
             "SPEC": "material specification", "SOP": "procedure", "QHN": "quality hold notice"}
# a project, supplier or material id given instead of the document id finds that entity's document series
_ID_PREFIX = {"PRJ-": "CTR-", "SUP-": "AGR-", "MAT-": "SPEC-"}
# A clause starts with its number then a capital letter. A PDF line wrap can leave "4.1 of Version 1."
# at the start of a line; the lowercase word (and a repeated number) mark it as a continuation.
_CLAUSE_RE = re.compile(r"^(\d+\.\d+)\s+([A-Z].*)$")
_HEADING_RE = re.compile(r"^(\d+)\.\s+(\S.*)$")


def _as_of() -> str:
    return str(yaml.safe_load(CONFIG_PATH.read_text())["as_of"])


def _error(code: str, message: str) -> dict[str, Any]:
    return {"source_id": SOURCE_ID, "error": {"code": code, "message": message}}


def _ok(location: str, rows: list[dict[str, Any]], warnings: list[str], truncated: bool = False) -> dict[str, Any]:
    if not rows:
        return _error("empty", f"no rows for {location}")
    return {"source_id": SOURCE_ID, "location": location, "as_of": _as_of(), "count": len(rows),
            "truncated": truncated, "rows": rows, "warnings": warnings}


# ---- parsing ----------------------------------------------------------------

def _docx_lines(path: Path) -> list[tuple[int | None, str]]:
    """Paragraphs and table rows in document order. DOCX has no fixed pages: page is None."""
    doc = Document(path)
    lines: list[tuple[int | None, str]] = []
    for child in doc.element.body.iterchildren():
        if child.tag.endswith("}p"):
            text = Paragraph(child, doc).text.strip()
            if text:
                lines.append((None, text))
        elif child.tag.endswith("}tbl"):
            for row in Table(child, doc).rows:
                lines.append((None, " | ".join(c.text.strip() for c in row.cells)))
    return lines


def _pdf_lines(path: Path) -> tuple[list[tuple[int | None, str]], list[str]]:
    reader = PdfReader(path)
    pages = [(page.extract_text() or "") for page in reader.pages]
    lines = [(n, ln.strip()) for n, text in enumerate(pages, start=1) for ln in text.splitlines() if ln.strip()]
    return lines, pages


def _parse_document(path: Path) -> dict[str, Any] | None:
    pages: list[str] = []
    if path.suffix.lower() == ".docx":
        lines, fmt = _docx_lines(path), "docx"
    elif path.suffix.lower() == ".pdf":
        (lines, pages), fmt = _pdf_lines(path), "pdf"
    else:
        return None

    header: dict[str, str] = {}
    clauses: list[dict[str, Any]] = []
    section, current = None, None
    for page, text in lines:
        m = _HEADER_RE.match(text)
        if m and not clauses:
            header[_HEADER_FIELDS[m.group(1).lower()]] = m.group(2).strip()
            continue
        h = _HEADING_RE.match(text)
        if h and not _CLAUSE_RE.match(text):
            section, current = f"{h.group(1)}. {h.group(2)}", None
            continue
        c = _CLAUSE_RE.match(text)
        if c and current is not None and c.group(1) == current["clause"]:
            c = None  # same number again: a wrapped line, not a new clause
        if c:
            current = {"clause": c.group(1), "section": section, "page": page, "lines": [c.group(2)]}
            clauses.append(current)
        elif current is not None:
            current["lines"].append(text)

    if "contract_id" not in header or "version" not in header or "effective_date" not in header:
        return None
    supersedes = header.get("supersedes", "")
    target = re.search(r"Version\s+(\d+)", supersedes, re.I)
    for c in clauses:
        body = c["lines"][1:]
        c["text"] = "\n".join(c["lines"])
        # PDF: a short body line that doesn't end a sentence is probably a table cell, not a wrapped fragment.
        c["contains_table_text"] = fmt == "pdf" and any(
            len(ln) <= TABLE_CELL_MAX_CHARS and not ln.endswith(".") for ln in body
        ) or fmt == "docx" and any(" | " in ln for ln in body)
        del c["lines"]
    return {
        "file": path.name, "format": fmt, "contract_id": header["contract_id"],
        "document": header.get("document"), "version": int(header["version"]),
        "effective_date": header["effective_date"],
        "supersedes_clauses": re.findall(r"\d+\.\d+", supersedes),
        "supersedes_version": int(target.group(1)) if target else None,
        "clauses": clauses, "pages": pages,
    }


def _load_all() -> list[dict[str, Any]]:
    docs = [d for p in sorted(DOCS_DIR.glob("*")) if (d := _parse_document(p)) is not None]
    return sorted(docs, key=lambda d: (d["contract_id"], d["version"]))


def _contract_id(ref: str) -> str:
    ref = ref.strip()
    for entity, series in _ID_PREFIX.items():
        if ref.upper().startswith(entity):
            return series + ref
    return ref


def _doc_type(doc_id: str) -> str:
    return DOC_TYPES.get(doc_id.split("-")[0].upper(), "document")


def _versions(contract_id: str) -> list[dict[str, Any]]:
    return [d for d in _load_all() if d["contract_id"].upper() == _contract_id(contract_id).upper()]


def _annotate(docs: list[dict[str, Any]], as_of: str) -> list[str]:
    """Add status to each document and clause; returns warnings about the version chain."""
    warnings: list[str] = []
    for d in docs:
        d["status"] = "in_force" if d["effective_date"] <= as_of else "pending"
    for d in docs:
        for c in d["clauses"]:
            holders = [x for x in docs if x["status"] == "in_force" and any(y["clause"] == c["clause"] for y in x["clauses"])]
            governing = max(holders, key=lambda x: (x["effective_date"], x["version"]), default=None)
            if d["status"] == "pending":
                c["status"] = "pending"
            elif governing is d:
                c["status"] = "governing"
            else:
                c["status"] = f"superseded_by_v{governing['version']}" if governing else "superseded"
                if governing and c["clause"] not in governing["supersedes_clauses"]:
                    warnings.append(f"v{governing['version']} restates clause {c['clause']} without declaring it in 'Supersedes'")
    return warnings


def _row(d: dict[str, Any], c: dict[str, Any]) -> dict[str, Any]:
    return {
        "contract_id": d["contract_id"], "doc_type": _doc_type(d["contract_id"]), "document": d["document"], "version": d["version"],
        "effective_date": d["effective_date"], "file": d["file"], "clause": c["clause"],
        "section": c["section"], "page": c["page"], "status": c["status"], "text": c["text"],
        "contains_table_text": c["contains_table_text"],
    }


def _table_warning(rows: list[dict[str, Any]]) -> list[str]:
    return ["some clause text includes table content, extracted as plain lines (a cell or a row per line); read rows and "
            "columns carefully and cite the page"] if any(r["contains_table_text"] for r in rows) else []


# ---- tools ------------------------------------------------------------------

def list_versions(contract_id: str) -> dict[str, Any]:
    docs = _versions(contract_id)
    if not docs:
        return _error("not_found", f"no documents for contract '{contract_id}'")
    warnings = _annotate(docs, _as_of())
    rows = [{
        "contract_id": d["contract_id"], "doc_type": _doc_type(d["contract_id"]), "document": d["document"], "version": d["version"],
        "effective_date": d["effective_date"], "status": d["status"], "file": d["file"], "format": d["format"],
        "pages": len(d["pages"]) or None, "supersedes_version": d["supersedes_version"],
        "supersedes_clauses": d["supersedes_clauses"],
    } for d in docs]
    return _ok(f"contract:{docs[0]['contract_id']}", rows, warnings)


def get_clauses(
    contract_id: str, clause: str | None = None, version: int | None = None, governing_only: bool = False,
) -> dict[str, Any]:
    docs = _versions(contract_id)
    if not docs:
        return _error("not_found", f"no documents for contract '{contract_id}'")
    warnings = _annotate(docs, _as_of())
    rows = [_row(d, c) for d in docs for c in d["clauses"]
            if (clause is None or c["clause"] == clause)
            and (version is None or d["version"] == version)
            and (not governing_only or c["status"] == "governing")]
    rows.sort(key=lambda r: (tuple(int(p) for p in r["clause"].split(".")), -r["version"]))
    if not rows:
        return _error("not_found", f"no clause matching clause={clause!r} version={version!r} in {docs[0]['contract_id']}")
    return _ok(f"clauses:{docs[0]['contract_id']}", rows[:MAX_ROWS], warnings + _table_warning(rows), len(rows) > MAX_ROWS)


SEARCH_MODE_ENV = "MRC_DOC_SEARCH"  # "keyword" (default) or "hybrid"; read at call time


def search_mode() -> str:
    return "hybrid" if os.environ.get(SEARCH_MODE_ENV, "keyword").lower() == "hybrid" else "keyword"


def _index_entries(docs: list[dict[str, Any]]) -> tuple[list[tuple[dict[str, Any], dict[str, Any]]], list[str]]:
    """The clauses of `docs` and the text each is indexed by (the contract and clause number help exact-word search)."""
    entries = [(d, c) for d in docs for c in d["clauses"]]
    return entries, [f"{d['contract_id']} version {d['version']} clause {c['clause']} {c['section']}: {c['text']}" for d, c in entries]


def index_texts() -> list[str]:
    """Every text the hybrid search indexes, for warming the embedding cache."""
    return _index_entries(_load_all())[1]


def _search_hybrid(query: str, docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Clauses ranked by BM25 and vector search together (reciprocal rank fusion). Each row says which rankers found it."""
    from mrc.retrieval.hybrid import HybridIndex

    entries, texts = _index_entries(docs)
    rows = []
    for hit in HybridIndex(texts).search(query, k=min(MAX_ROWS, 10)):
        d, c = entries[hit.index]
        row = _row(d, c)
        rows.append(dict(row, score=round(hit.score, 4), snippet=row.pop("text")[:SNIPPET_CHARS],
                         ranked_by={"bm25": hit.bm25_rank, "vector": hit.vector_rank}))
    return rows


def search_docs(query: str, contract_id: str | None = None) -> dict[str, Any]:
    """Search over clauses: keyword (ranked by how many query words a clause contains) or, with MRC_DOC_SEARCH=hybrid,
    BM25 plus vector search."""
    terms = [t for t in re.findall(r"\w+", query.lower()) if len(t) > 1]
    if not terms:
        return _error("empty", "query has no searchable words")
    docs = _versions(contract_id) if contract_id else _load_all()
    if not docs:
        return _error("not_found", f"no documents for contract '{contract_id}'")
    warnings: list[str] = []
    for cid in {d["contract_id"] for d in docs}:
        warnings += _annotate([d for d in docs if d["contract_id"] == cid], _as_of())
    if search_mode() == "hybrid":
        rows = _search_hybrid(query, docs)
        return _ok(f"search~'{query}'", rows, warnings, False)
    hits = []
    for d in docs:
        for c in d["clauses"]:
            haystack = c["text"].lower()
            score = sum(1 for t in terms if t in haystack)
            if score:
                hits.append((score, d["contract_id"], d["version"], _row(d, c)))
    hits.sort(key=lambda h: (-h[0], h[1], -h[2]))  # best match first, then newest version
    rows = []
    for score, *_, row in hits[:MAX_ROWS]:
        row = dict(row, score=score, snippet=row.pop("text")[:SNIPPET_CHARS])
        rows.append(row)
    return _ok(f"search~'{query}'", rows, warnings, len(hits) > MAX_ROWS)


def get_page(contract_id: str, version: int, page: int) -> dict[str, Any]:
    """Raw text of one PDF page, to verify a citation. DOCX has no pages."""
    docs = [d for d in _versions(contract_id) if d["version"] == version]
    if not docs:
        return _error("not_found", f"no version {version} for contract '{contract_id}'")
    d = docs[0]
    if d["format"] != "pdf":
        return _error("not_found", f"{d['file']} is a DOCX with no fixed pages; use get_clauses")
    if not 1 <= page <= len(d["pages"]):
        return _error("not_found", f"{d['file']} has {len(d['pages'])} page(s), asked for {page}")
    return _ok(f"{d['file']}!page{page}", [{
        "contract_id": d["contract_id"], "version": version, "effective_date": d["effective_date"],
        "file": d["file"], "page": page, "text": d["pages"][page - 1],
    }], [])
