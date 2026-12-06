"""A RAG-példablokk részei és a példák forrása (adatbázis nélkül)."""

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import rag

ANALYST = {"title": "Junior Data Analyst", "description": "SQL, Power BI"}
BA = {"title": "Business Analyst", "description": "Requirements, workshops"}


def fake_load_postings(conn: object, ids: list[str]) -> list[dict]:
    """A load_postings() helyettesítője: minden azonosítóhoz egy kitalált hirdetés.

    Parameters
    ----------
    conn : object
        Nem használja.
    ids : list[str]
        A kért azonosítók.

    Returns
    -------
    list[dict]
        Például {"id": "tr1", "title": "Title tr1", "description": "text"}.
    """
    postings = []
    for job_id in ids:
        postings.append({"id": job_id, "title": f"Title {job_id}", "description": "text"})
    return postings


# --- exercise 1 -------------------------------------------------------------


def test_format_example_has_number_label_title_description() -> None:
    """Egy példa: sorszám és döntés, cím, leírás."""
    assert rag.format_example(1, ANALYST, "jelentkeznék") == "Example 1, his decision: jelentkeznék\nTitle: Junior Data Analyst\nDescription: SQL, Power BI"


def test_format_example_cuts_long_description() -> None:
    """A hosszú leírás EXAMPLE_CHARS karakternél elvágódik."""
    posting = {"title": "Data Engineer", "description": "x" * (rag.EXAMPLE_CHARS + 500)}
    text = rag.format_example(2, posting, "talán")
    assert text.endswith("Description: " + "x" * rag.EXAMPLE_CHARS)


def test_format_example_without_description() -> None:
    """Leírás nélkül a Description sor üres."""
    posting = {"title": "Data Engineer", "description": None}
    assert rag.format_example(3, posting, "nem").endswith("Description: ")


# --- exercise 2 -------------------------------------------------------------


def test_format_examples_numbers_from_one_with_header() -> None:
    """A blokk a fejléccel indul, a példák 1-től számozódnak, üres sor választja el őket."""
    block = rag.format_examples([(ANALYST, "jelentkeznék"), (BA, "nem")])
    first = rag.format_example(1, ANALYST, "jelentkeznék")
    second = rag.format_example(2, BA, "nem")
    assert block == rag.HEADER + "\n\n" + first + "\n\n" + second


def test_format_examples_empty_list_gives_no_block() -> None:
    """Példák nélkül nincs blokk."""
    assert rag.format_examples([]) == ""


# --- exercise 3 -------------------------------------------------------------

NEIGHBOURS = [("a", 1.000), ("b", 0.95), ("c", 0.93), ("d", 0.92), ("e", 0.91), ("f", 0.90)]


def test_pick_examples_skips_near_duplicates_and_keeps_k() -> None:
    """A majdnem-duplikátum kimarad, és legfeljebb k szomszéd marad."""
    # "a" (1.000) is practically the same posting, so it never becomes an example.
    assert rag.pick_examples(NEIGHBOURS, k=3) == ["b", "c", "d"]


def test_pick_examples_with_fewer_neighbours_than_k() -> None:
    """Ha kevesebb a szomszéd, mint k, mind megmarad."""
    assert rag.pick_examples(NEIGHBOURS[1:3], k=5) == ["b", "c"]


# --- exercise 4 -------------------------------------------------------------


def test_examples_come_only_from_the_train_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """A példák csak a tanítóhalmazból jönnek."""
    import embed
    import llm_score

    split = {
        "tr1": {"label": "nem", "split": "train"},
        "tr2": {"label": "talán", "split": "train"},
        "te1": {"label": "jelentkeznék", "split": "test"},
    }
    asked = {}

    def fake_nearest(conn: object, job_id: str, candidates: list[str], k: int, key: str | None = None) -> list[tuple[str, float]]:
        """Megjegyzi a jelölteket, és két szomszédot ad vissza."""
        asked["candidates"] = sorted(candidates)
        return [("tr2", 0.95), ("tr1", 0.93)]

    monkeypatch.setattr(embed, "nearest", fake_nearest)
    monkeypatch.setattr(llm_score, "load_postings", fake_load_postings)
    block = rag.examples_for(None, "te1", split)
    # The test posting is never a candidate.
    assert asked["candidates"] == ["tr1", "tr2"]
    assert "Example 1, his decision: talán\nTitle: Title tr2" in block


# --- leave-one-out pool -------------------------------------------------------


def test_pool_all_offers_every_labelled_posting(monkeypatch: pytest.MonkeyPatch) -> None:
    """A pool="all" minden címkézett hirdetést felkínál jelöltnek."""
    import embed
    import llm_score

    split = {
        "tr1": {"label": "nem", "split": "train"},
        "te1": {"label": "jelentkeznék", "split": "test"},
        "te2": {"label": "talán", "split": "test"},
    }
    asked = {}

    def fake_nearest(conn: object, job_id: str, candidates: list[str], k: int, key: str | None = None) -> list[tuple[str, float]]:
        """Megjegyzi a jelölteket, és egy szomszédot ad vissza."""
        asked["candidates"] = list(candidates)
        return [("te2", 0.95)]

    monkeypatch.setattr(embed, "nearest", fake_nearest)
    monkeypatch.setattr(llm_score, "load_postings", fake_load_postings)
    block = rag.examples_for(None, "te1", split, pool="all")
    # Every labelled posting is offered; nearest() itself leaves out te1.
    assert asked["candidates"] == ["te1", "te2", "tr1"]
    assert "his decision: talán\nTitle: Title te2" in block


def test_profile_embedding_is_used_for_the_neighbours(monkeypatch: pytest.MonkeyPatch) -> None:
    """Az embedding="profile" a profilok embeddingjével keresi a szomszédokat."""
    import embed
    import llm_score

    split = {"tr1": {"label": "nem", "split": "train"}, "te1": {"label": "talán", "split": "test"}}
    asked = {}

    def fake_nearest(conn: object, job_id: str, candidates: list[str], k: int, key: str | None = None) -> list[tuple[str, float]]:
        """Megjegyzi, melyik embeddinggel keresett."""
        asked["key"] = key
        return [("tr1", 0.9)]

    monkeypatch.setattr(embed, "nearest", fake_nearest)
    monkeypatch.setattr(llm_score, "load_postings", fake_load_postings)
    rag.examples_for(None, "te1", split, embedding="profile")
    assert asked["key"] == embed.PROFILE_KEY
