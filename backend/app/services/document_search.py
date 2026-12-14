"""Search a patient's documents by what they say, not by what they are called.

`MedicalDocument` has carried a title and a file path since it was written; P1-12
gave it `content_text` (alembic 0054). This is the query side.

The rules are the ones this fleet has already paid for:

* **Every word is required** (AND). A search that returns anything containing any
  word answers a question nobody asked. UniRep shipped the other version and its
  two-word queries returned nothing at all.
* **A one-character query is refused, not answered.** "No documents match" reads
  as a statement about the hospital's records; "type more" is a statement about
  the query, and it is the true one.
* **A document with no extracted text is not a document that does not match.** The
  reply counts them separately, so a clerk can tell "the text has not been
  extracted yet" from "this patient never had that report".
* **The snippet is where the match is**, not the first 80 characters, because a
  hit the reader cannot see is a hit they will not trust.

On speed, honestly: this is a `LIKE` scan over a nullable TEXT column, with no
index — an index cannot serve a leading wildcard, and pretending otherwise would
be worse than the scan. The column is mostly NULL in a live hospital, and a ward's
worth of documents is thousands, not millions. **The threshold for replacing this
with an FTS5 virtual table** is measured, not guessed: when a search over the
whole register takes longer than 250 ms on the hospital's own server, FTS5 over
this same column is the next step, and `tests/test_document_search.py` records the
measurement that justifies it rather than leaving a TODO.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.medical_document import MedicalDocument

__all__ = [
    "MIN_QUERY",
    "SearchOutcome",
    "SearchResult",
    "search_documents",
    "terms",
]

#: Below this a query is refused: one character matches nearly everything.
MIN_QUERY = 2

#: Words too common to require. Short on purpose: an entry here is a word whose
#: absence says nothing about a document.
_STOPWORDS = frozenset({"a", "an", "and", "of", "the", "in", "on", "to", "for", "with"})

_WORD = re.compile(r"[a-z0-9]+")


def terms(query: str) -> tuple[list[str], list[str]]:
    """(required, dropped) — the words the query must contain, and the ones ignored."""
    words = _WORD.findall(str(query or "").lower())
    required: list[str] = []
    dropped: list[str] = []
    for word in words:
        if word in _STOPWORDS:
            if word not in dropped:
                dropped.append(word)
        elif word not in required:
            required.append(word)
    return required, dropped


def _snippet(text: str, required: list[str], width: int = 120) -> str:
    """A window of the document around the first required word it contains."""
    lowered = text.lower()
    at = -1
    for word in required:
        found = lowered.find(word)
        if found != -1 and (at == -1 or found < at):
            at = found
    if at == -1:
        return text[:width].strip()
    start = max(0, at - width // 3)
    end = min(len(text), start + width)
    piece = " ".join(text[start:end].split())
    return ("…" if start else "") + piece + ("…" if end < len(text) else "")


@dataclass(frozen=True)
class SearchResult:
    """One document that matched, and where."""

    document: MedicalDocument
    snippet: str
    matched: list[str]

    @property
    def score(self) -> int:
        """How many of the required words appear, and how often.

        A count, not a tf-idf weight: the register is small and a clerk reads the
        list, so a number they can check by eye beats one they cannot.
        """
        lowered = (self.document.content_text or "").lower()
        return sum(lowered.count(word) for word in self.matched)


@dataclass(frozen=True)
class SearchOutcome:
    """The answer, and what it is not.

    ``reason`` is set when the query was refused, and the caller must show it
    instead of "no documents match" — the two mean different things.
    """

    results: list[SearchResult]
    dropped: list[str]
    without_text: int
    scanned: int
    reason: str = ""

    @property
    def ok(self) -> bool:
        return not self.reason


async def search_documents(
    db: AsyncSession,
    query: str,
    *,
    limit: int = 50,
    patient_id: int | None = None,
) -> SearchOutcome:
    """Find documents whose extracted text contains every word of ``query``.

    ``patient_id`` narrows to one patient's file, which is how the MRD screen uses
    it; omitting it searches the register, which is how an audit does.
    """
    # The length of the query as typed, not of its words: "5%" is a real query
    # about a dose, and one character is not a query at all.
    if len(str(query or "").strip()) < MIN_QUERY:
        return SearchOutcome([], [], 0, 0, reason=f"Type at least {MIN_QUERY} characters.")

    required, dropped = terms(query)
    if not required:
        if dropped:
            return SearchOutcome([], dropped, 0, 0,
                                  reason="That is all common words — add a word that describes the document.")
        return SearchOutcome([], [], 0, 0, reason=f"Type at least {MIN_QUERY} characters.")

    base = select(MedicalDocument)
    if patient_id is not None:
        base = base.where(MedicalDocument.patient_id == patient_id)

    # Every word must appear. One LIKE per word, ANDed — not one LIKE of the whole
    # phrase, which needs the words adjacent and returns nothing for a reordering.
    for word in required:
        base = base.where(MedicalDocument.content_text.ilike(f"%{word}%"))

    rows = list((await db.execute(base.order_by(MedicalDocument.document_date.desc()))).scalars().all())

    # How many documents in scope have no text at all — the number that tells a
    # clerk "not extracted yet" apart from "not there".
    without = select(func.count()).select_from(MedicalDocument).where(
        or_(MedicalDocument.content_text.is_(None), MedicalDocument.content_text == "")
    )
    total = select(func.count()).select_from(MedicalDocument)
    if patient_id is not None:
        without = without.where(MedicalDocument.patient_id == patient_id)
        total = total.where(MedicalDocument.patient_id == patient_id)
    without_text = int((await db.execute(without)).scalar_one() or 0)
    scanned = int((await db.execute(total)).scalar_one() or 0)

    results = [
        SearchResult(document=row, snippet=_snippet(row.content_text or "", required), matched=required)
        for row in rows
    ]
    results.sort(key=lambda r: (-r.score, -r.document.document_date.timestamp()))
    return SearchOutcome(results[:limit], dropped, without_text, scanned)
