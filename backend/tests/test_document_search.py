"""P1-12, the HMS half: a document can be searched by what it says.

The model gained `content_text` (alembic 0054), `services/document_search.py` is the
query side, and `GET /medical-documents/search` is the door. These tests pin the
rules that make the answer trustworthy, and the one measurement that decides when
a scan should become an FTS5 table.

The fixture is a real migrated database, so the migration is exercised rather than
assumed: if 0054 does not apply, every test here fails at setup.
"""

from __future__ import annotations

import time

import pytest
from app.models.medical_document import MedicalDocument
from app.services.document_search import MIN_QUERY, search_documents, terms
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.fixture()
async def migrated_session(tmp_path):
    """A database built by the real Alembic chain, 0054 included."""
    from unittest import mock

    import app.models  # noqa: F401
    from app.config import runtime_paths as paths_module
    from app.config import settings as settings_module
    from app.db import session as session_module

    root = tmp_path / "hhms-docsearch"
    root.mkdir()

    with mock.patch.object(paths_module, "application_root", lambda: root), \
         mock.patch.object(settings_module, "ROOT_DIR", root), \
         mock.patch.dict(
             "os.environ",
             {
                 "HHMS_APPLICATION_ROOT": str(root),
                 "DATABASE_URL": f"sqlite+aiosqlite:///{(root / 'data' / 'hhms.sqlite3').as_posix()}",
                 "ENVIRONMENT": "test",
             },
         ):
        settings_module.get_settings.cache_clear()
        session_module.get_engine.cache_clear()
        session_module.get_session_factory.cache_clear()

        from app.startup import prepare_runtime

        prepare_runtime()

        engine = create_async_engine(
            f"sqlite+aiosqlite:///{(root / 'data' / 'hhms.sqlite3').as_posix()}"
        )
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            yield session

        await engine.dispose()
        settings_module.get_settings.cache_clear()
        session_module.get_engine.cache_clear()
        session_module.get_session_factory.cache_clear()


async def _document(session, *, number="MRD/2026/1", title="Discharge summary",
                    content=None, patient_id=1, document_id=None):
    """A document row, written the way the model requires."""
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    row = MedicalDocument(
        patient_id=patient_id,
        document_number=number,
        document_type="Clinical",
        document_title=title,
        document_date=now,
        uploaded_by=1,
        document_year=2026,
        storage_tier="live",
        is_current_year=True,
        content_text=content,
        created_at=now,
        updated_at=now,
    )
    if document_id is not None:
        row.id = document_id
    session.add(row)
    await session.commit()
    return row


# ------------------------------------------------------------------ the column

async def test_the_migration_added_the_column(migrated_session):
    columns = (await migrated_session.execute(text("PRAGMA table_info('MedicalDocument')"))).all()
    names = {row[1] for row in columns}
    assert "content_text" in names, "alembic 0054 did not apply"


async def test_a_document_with_no_text_is_null_not_empty(migrated_session):
    """NULL says "nothing has read this"; "" would say "it says nothing"."""
    row = await _document(migrated_session, content=None)
    stored = (await migrated_session.execute(
        select(MedicalDocument.content_text).where(MedicalDocument.id == row.id)
    )).scalar_one()
    assert stored is None


# -------------------------------------------------------------------- the terms

def test_every_word_is_required_and_common_words_are_dropped():
    required, dropped = terms("histopathology report of the liver")
    assert required == ["histopathology", "report", "liver"], required
    assert dropped == ["of", "the"], dropped


def test_a_repeated_word_is_required_once():
    assert terms("liver liver")[0] == ["liver"]


def test_punctuation_does_not_make_a_word():
    assert terms("liver, spleen; kidney")[0] == ["liver", "spleen", "kidney"]


# ------------------------------------------------------------------- searching

async def test_a_two_word_query_finds_the_document(migrated_session):
    await _document(migrated_session, content="Histopathology report of the liver: benign.")
    outcome = await search_documents(migrated_session, "histopathology liver")
    assert len(outcome.results) == 1, outcome.reason
    assert outcome.results[0].document.document_number == "MRD/2026/1"


async def test_the_words_need_not_be_adjacent_or_in_order(migrated_session):
    """The UniRep defect: a phrase LIKE needs adjacency and finds nothing here."""
    await _document(migrated_session, content="Biopsy of the liver was sent; the histopathology came back benign.")
    outcome = await search_documents(migrated_session, "histopathology liver")
    assert len(outcome.results) == 1


async def test_one_missing_word_means_no_match(migrated_session):
    await _document(migrated_session, content="Histopathology report of the liver.")
    outcome = await search_documents(migrated_session, "histopathology kidney")
    assert outcome.results == []
    assert not outcome.reason, "a genuine no-match must not be reported as a refusal"


async def test_a_one_character_query_is_refused_not_answered(migrated_session):
    await _document(migrated_session, content="Liver.")
    outcome = await search_documents(migrated_session, "l")
    assert outcome.results == []
    assert "at least" in outcome.reason
    assert MIN_QUERY == 2


async def test_a_query_of_only_stopwords_says_so(migrated_session):
    outcome = await search_documents(migrated_session, "of the")
    assert outcome.results == []
    assert "common words" in outcome.reason


async def test_documents_without_text_are_counted_separately(migrated_session):
    """'Not extracted yet' and 'not there' are different answers."""
    await _document(migrated_session, number="A", content="Histopathology of the liver.")
    await _document(migrated_session, number="B", content=None)
    await _document(migrated_session, number="C", content=None)
    outcome = await search_documents(migrated_session, "histopathology")
    assert len(outcome.results) == 1
    assert outcome.without_text == 2
    assert outcome.scanned == 3


async def test_the_snippet_shows_where_the_match_is(migrated_session):
    filler = " ".join(["filler"] * 60)
    await _document(migrated_session, content=f"{filler} histopathology of the liver {filler}")
    outcome = await search_documents(migrated_session, "histopathology")
    snippet = outcome.results[0].snippet
    assert "histopathology" in snippet.lower()
    assert len(snippet) < 200


async def test_a_more_frequent_match_ranks_first(migrated_session):
    await _document(migrated_session, number="once", content="Liver mentioned once.")
    await _document(migrated_session, number="often", content="Liver liver liver, all about the liver.")
    outcome = await search_documents(migrated_session, "liver")
    assert [r.document.document_number for r in outcome.results] == ["often", "once"]


async def test_the_search_can_be_narrowed_to_one_patient(migrated_session):
    await _document(migrated_session, number="p1", patient_id=1, content="Liver biopsy.")
    await _document(migrated_session, number="p2", patient_id=2, content="Liver biopsy.")
    outcome = await search_documents(migrated_session, "liver", patient_id=2)
    assert [r.document.document_number for r in outcome.results] == ["p2"]
    assert outcome.scanned == 1


async def test_case_does_not_matter(migrated_session):
    await _document(migrated_session, content="HISTOPATHOLOGY of the LIVER")
    assert (await search_documents(migrated_session, "histopathology liver")).results


async def test_a_percent_sign_is_a_character_not_a_wildcard(migrated_session):
    """A user typing '%' must not match every document in the register."""
    await _document(migrated_session, number="plain", content="No symbol here.")
    await _document(migrated_session, number="pct", content="Dose was 5% of the total.")
    outcome = await search_documents(migrated_session, "5%")
    assert [r.document.document_number for r in outcome.results] == ["pct"]


# ------------------------------------------------------ when a scan should stop

async def test_the_scan_is_fast_enough_at_this_register_s_scale(migrated_session):
    """The measurement the docstring promises, not a TODO.

    250 documents of ~2 kB each — a decade of one patient, or a busy ward's year —
    must search in well under a quarter of a second. If this ever fails, the answer
    is an FTS5 virtual table over `content_text`, and the number that justified the
    change is this one.
    """
    body = ("Histopathology of the liver, spleen and kidney. " * 40).strip()
    for index in range(250):
        await _document(migrated_session, number=f"bulk-{index}", content=body)

    started = time.perf_counter()
    outcome = await search_documents(migrated_session, "histopathology liver")
    elapsed = time.perf_counter() - started

    assert len(outcome.results) == 50, "the default limit is 50"
    assert elapsed < 0.25, f"{elapsed * 1000:.0f} ms for 250 documents — time to move to FTS5"


# ------------------------------------------------------------------- the door

def test_the_endpoint_is_reachable_and_search_returns_the_document(tmp_path):
    """The route, not just the service.

    `/medical-documents/search` has to be declared before `/medical-documents/{id}`
    or FastAPI hands "search" to the int path parameter and answers 422 — the
    classic ordering bug, and the reason this test goes through HTTP.
    """
    import os
    from unittest import mock

    from app.config import runtime_paths as paths_module
    from app.config import settings as settings_module
    from app.db import session as session_module
    from fastapi.testclient import TestClient

    root = tmp_path / "hhms-docsearch-api"
    root.mkdir()

    with mock.patch.object(paths_module, "application_root", lambda: root), \
         mock.patch.object(settings_module, "ROOT_DIR", root), \
         mock.patch.dict(
             "os.environ",
             {
                 "HHMS_APPLICATION_ROOT": str(root),
                 "DATABASE_URL": f"sqlite+aiosqlite:///{(root / 'data' / 'hhms.sqlite3').as_posix()}",
                 "ENVIRONMENT": "test",
             },
         ):
        settings_module.get_settings.cache_clear()
        session_module.get_engine.cache_clear()
        session_module.get_session_factory.cache_clear()

        from app.startup import prepare_runtime

        prepare_runtime()

        # The migration that seeds ModuleState has run, but the medical-records
        # module is optional and off by default; the QA harness knows how to turn
        # every module on, and an end-to-end test needs it on.
        from tests._qa_harness import _enable_every_module  # noqa: PLC0415

        _enable_every_module()

        from app.app import create_application  # noqa: PLC0415 - after the env is in place

        application = create_application()
        with TestClient(application) as client:
            from tests._qa_harness import auth_headers

            headers = auth_headers()

            # The route resolves to the search handler, not to /{document_id}.
            response = client.get("/api/v1/medical-documents/search", params={"q": "ab"}, headers=headers)
            assert response.status_code == 200, response.text
            body = response.json()
            assert "results" in body and "without_text" in body, body

            # A one-character query is refused with a reason, not with a 422.
            short = client.get("/api/v1/medical-documents/search", params={"q": "a"}, headers=headers)
            assert short.status_code == 200
            assert short.json()["results"] == []
            assert "at least" in short.json()["reason"]

        os.environ.pop("HHMS_APPLICATION_ROOT", None)
        settings_module.get_settings.cache_clear()
        session_module.get_engine.cache_clear()
        session_module.get_session_factory.cache_clear()
