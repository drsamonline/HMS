"""Fill `MedicalDocument.content_text` from the stored file.

P1-12's other half: the column and the search exist, and neither is any use until
something has read a document. This is that something.

What it reads, and what it refuses
----------------------------------
| File | What happens |
|---|---|
| `.txt`, `.md`, `.csv`, `.tsv`, `.json`, `.html` | read as text (HTML through a tag stripper) |
| `.pdf` | read through `pypdf` **if it is installed**; otherwise refused by name with the reason |
| `.docx` | read through `python-docx` **if it is installed**; otherwise refused by name with the reason |
| anything else | refused by name — a `.jpg` scan is not text, and saying so is the answer |

The two optional libraries are not added to `requirements.txt` by this change. A
hospital that stores scans needs OCR, not a PDF text extractor, and adding a
dependency to the server for a column that would then hold nothing is the kind of
guess this repository keeps refusing to make. When the dependency is installed,
this reads the file; when it is not, it says which one is missing.

    python3 scripts/extract_document_text.py --id 42
    python3 scripts/extract_document_text.py --all --limit 500
    python3 scripts/extract_document_text.py --all --dry-run

Exit 0 the run completed, 1 at least one document could not be read, 2 misuse.
"""

from __future__ import annotations

import argparse
import asyncio
import html
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

PLAIN = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".xml", ".yaml", ".yml"}
_SCRIPT_STYLE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_TAGS = re.compile(r"<[^>]+>")


def read_text_file(path: Path) -> str:
    """A text file, decoded the way a hospital's files actually arrive."""
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def read_html(path: Path) -> str:
    source = read_text_file(path)
    source = _SCRIPT_STYLE.sub(" ", source)
    source = _TAGS.sub(" ", source)
    return re.sub(r"[ \t]+", " ", html.unescape(source)).strip()


def read_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError as exc:
        raise RuntimeError("pypdf is not installed — `pip install pypdf`, then re-run") from exc
    reader = PdfReader(str(path))
    return "\n".join((page.extract_text() or "") for page in reader.pages).strip()


def read_docx(path: Path) -> str:
    try:
        import docx  # type: ignore
    except ImportError as exc:
        raise RuntimeError("python-docx is not installed — `pip install python-docx`, then re-run") from exc
    document = docx.Document(str(path))
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.append(" ".join(cell.text for cell in row.cells))
    return "\n".join(part for part in parts if part).strip()


def _guarded(reader, path: Path) -> str:
    """Run a reader and turn any failure into a sentence naming the file.

    A corrupt PDF raises ``PdfStreamError`` from deep inside pypdf, and a
    password-protected one raises something else again. The caller wants one
    line per document, not a traceback that stops the sweep at file 300.
    """
    try:
        return reader(path)
    except RuntimeError:
        raise
    except Exception as exc:  # noqa: BLE001 - the whole point is to name it
        raise RuntimeError(f"{path.name}: {type(exc).__name__}: {exc}") from exc


def extract(path: Path) -> str:
    """The text of one file, or a RuntimeError naming why it cannot be read."""
    if not path.exists():
        raise RuntimeError(f"file is not there: {path}")
    suffix = path.suffix.lower()
    if suffix in PLAIN:
        return read_text_file(path).strip()
    if suffix in {".html", ".htm"}:
        return read_html(path)
    if suffix == ".pdf":
        return _guarded(read_pdf, path)
    if suffix == ".docx":
        return _guarded(read_docx, path)
    raise RuntimeError(f"{suffix or 'no extension'} is not a text format this reader knows")


async def _run(args: argparse.Namespace) -> int:
    from app.db.session import get_session_factory
    from app.models.medical_document import MedicalDocument
    from sqlalchemy import select

    factory = get_session_factory()
    failures = 0
    done = 0
    skipped = 0

    async with factory() as session:
        statement = select(MedicalDocument).order_by(MedicalDocument.id)
        if args.id:
            statement = statement.where(MedicalDocument.id == args.id)
        elif args.all:
            if not args.force:
                statement = statement.where(MedicalDocument.content_text.is_(None))
            if args.limit:
                statement = statement.limit(args.limit)
        rows = list((await session.execute(statement)).scalars().all())

        if not rows:
            print("nothing to read — no document matched")
            return 0

        for document in rows:
            if not document.file_path:
                print(f"skip  #{document.id} {document.document_number}: no file_path on the record")
                skipped += 1
                continue
            path = Path(document.file_path)
            if not path.is_absolute():
                path = REPO_ROOT / path
            try:
                text = extract(path)
            except RuntimeError as exc:
                print(f"FAIL  #{document.id} {document.document_number}: {exc}")
                failures += 1
                continue
            if not text:
                print(f"skip  #{document.id} {document.document_number}: the file holds no extractable text")
                skipped += 1
                continue
            print(f"ok    #{document.id} {document.document_number}: {len(text):,} characters"
                  + ("  (dry run)" if args.dry_run else ""))
            if not args.dry_run:
                document.content_text = text
            done += 1

        if not args.dry_run:
            await session.commit()

    print(f"\n{done} read, {skipped} skipped, {failures} could not be read"
          + (" — nothing written (--dry-run)" if args.dry_run else ""))
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Extract a medical document's text into content_text.")
    which = ap.add_mutually_exclusive_group(required=True)
    which.add_argument("--id", type=int, help="one document by id")
    which.add_argument("--all", action="store_true", help="every document without text")
    ap.add_argument("--limit", type=int, default=0, help="stop after N documents")
    ap.add_argument("--force", action="store_true", help="re-read documents that already have text")
    ap.add_argument("--dry-run", action="store_true", help="say what would happen, write nothing")
    args = ap.parse_args(argv)
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
