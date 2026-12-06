"""Az LLM-pontozó felosztása, promptja és válaszellenőrzése (API és adatbázis nélkül)."""

import json
import pathlib
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

import llm_score
from llm_score import make_split, parse_verdict, posting_message, prompt_version

POSTING = {"title": "Data Engineer", "company": "X", "location": None, "place_label": None, "salary_info": None, "techs": None, "description": "SQL"}


def labels(n_yes: int, n_maybe: int, n_no: int) -> dict[str, str]:
    """Kitalált címkék, döntésenként a megadott darabszámmal.

    Parameters
    ----------
    n_yes : int
        Ennyi „jelentkeznék”.
    n_maybe : int
        Ennyi „talán”.
    n_no : int
        Ennyi „nem”.

    Returns
    -------
    dict[str, str]
        Például {"jelentkeznék-0": "jelentkeznék", ...}.
    """
    out = {}
    for decision, n in (("jelentkeznék", n_yes), ("talán", n_maybe), ("nem", n_no)):
        for i in range(n):
            out[f"{decision}-{i}"] = decision
    return out


def count_starting_with(ids: list[str], prefix: str) -> int:
    """Hány azonosító kezdődik a megadott előtaggal.

    Parameters
    ----------
    ids : list[str]
        Az azonosítók.
    prefix : str
        Az előtag.

    Returns
    -------
    int
        A darabszám.
    """
    count = 0
    for job_id in ids:
        if job_id.startswith(prefix):
            count += 1
    return count


def test_split_keeps_label_shares() -> None:
    """A felosztás minden döntésből 30%-ot tesz a tesztbe."""
    split = make_split(labels(17, 28, 40), 0.3, seed=42)
    tests = []
    for job_id, part in split.items():
        if part == "test":
            tests.append(job_id)
    assert count_starting_with(tests, "jelentkeznék") == 5
    assert count_starting_with(tests, "talán") == 8
    assert count_starting_with(tests, "nem") == 12


def test_split_is_reproducible_and_seed_dependent() -> None:
    """Ugyanaz a seed ugyanazt a felosztást adja, más seed mást."""
    pool = labels(10, 10, 10)
    assert make_split(pool, 0.3, seed=1) == make_split(pool, 0.3, seed=1)
    assert make_split(pool, 0.3, seed=1) != make_split(pool, 0.3, seed=2)


def test_prompt_version_changes_with_profile() -> None:
    """A profil változásával a promptverzió is változik."""
    version_a = prompt_version("v3", "rubric", "profile A")
    version_b = prompt_version("v3", "rubric", "profile B")
    assert version_a != version_b
    assert version_a.startswith("v3-")


def test_prompt_files_keep_stored_versions() -> None:
    """A promptfájlok ujjlenyomata megegyezik a tárolt pontok verziójával."""
    from llm_score import PROFILE_FILE, system_prompt

    if not PROFILE_FILE.exists():
        pytest.skip("eval/profile.md is local only")
    # The profile changed on 2026-12-05 (new target roles), so every version got a new hash;
    # scores stored before that keep their old names (v2-9b6dcbaf, v3-cccf4eb2).
    assert prompt_version("v2", *system_prompt("v2")) == "v2-c8f0cb18"
    assert prompt_version("v3", *system_prompt("v3")) == "v3-85aedbb5"
    assert prompt_version("v6", *system_prompt("v6")) == "v6-57570a44"
    assert prompt_version("v7", *system_prompt("v7")) == "v7-7e68a70e"


def test_posting_message_skips_empty_fields() -> None:
    """Az üres mezők (None és "") kimaradnak az üzenetből."""
    posting = {"title": "Data Engineer", "company": "X", "location": None, "place_label": "Hibrid", "salary_info": "", "techs": None, "description": "SQL"}
    text = posting_message(posting)
    assert text == "Title: Data Engineer\nCompany: X\nWork mode: Hibrid\nDescription: SQL"


def verdict(**changes: object) -> str:
    """Egy érvényes válasz JSON-ként, a megadott mezők felülírásával.

    Parameters
    ----------
    **changes : object
        A felülírandó mezők, pl. score=0.

    Returns
    -------
    str
        A válasz JSON-szövege.
    """
    answer = {"pros": ["SQL"], "cons": [], "missing": [], "decision": "talán", "score": 5}
    answer.update(changes)
    return json.dumps(answer)


def test_parse_verdict_accepts_valid_answer() -> None:
    """Az érvényes válasz átmegy."""
    assert parse_verdict(verdict())["score"] == 5


@pytest.mark.parametrize("bad", [verdict(score=0), verdict(score=11), verdict(decision="igen")])
def test_parse_verdict_rejects_out_of_contract(bad: str) -> None:
    """A tartományon kívüli pont és az ismeretlen döntés ValueError."""
    with pytest.raises(ValueError):
        parse_verdict(bad)


def test_user_message_puts_examples_before_the_posting() -> None:
    """RAG-gal a példák a hirdetés elé kerülnek; nélküle csak a hirdetés marad."""
    from llm_score import user_message

    assert user_message(POSTING) == posting_message(POSTING)
    text = user_message(POSTING, "EXAMPLES")
    assert text.startswith("EXAMPLES\n\nPosting to decide on:\nTitle: Data Engineer")


# --- the parts of a request, the database row and the batch loop ---------------------


def test_request_puts_rules_in_system_and_posting_in_a_user_message() -> None:
    """A szabályok és a profil a rendszerpromptba, a hirdetés a felhasználói üzenetbe kerül."""
    from llm_score import request_params

    params = request_params("claude-haiku-5-5", "medium", "RULES", "PROFILE", POSTING)
    system_texts = []
    for part in params["system"]:
        system_texts.append(part["text"])
    assert system_texts == ["RULES", "PROFILE"]
    assert params["messages"] == [{"role": "user", "content": posting_message(POSTING)}]


class FakeUsage:
    """A message.usage helyettesítője: 100 friss és 900 cache-ből olvasott bemeneti token."""

    input_tokens = 100
    output_tokens = 20
    cache_read_input_tokens = 900
    cache_creation_input_tokens = None


class FakeConnection:
    """Adatbázis-kapcsolat helyettesítője, amely csak megjegyzi a lefuttatott SQL-t."""

    def __init__(self) -> None:
        """Üres utasításlistával indul."""
        self.statements = []

    def execute(self, sql: str, params: tuple | None = None) -> None:
        """Megjegyzi az utasítást és a paramétereit.

        Parameters
        ----------
        sql : str
            Az SQL-utasítás.
        params : tuple | None, optional
            A paraméterei.
        """
        self.statements.append((sql, params))

    def commit(self) -> None:
        """Nem csinál semmit."""


def test_save_overwrites_a_rerun_instead_of_adding_a_row() -> None:
    """Egy újrafuttatás felülírja a sort, és a bemeneti tokenekben a cache is benne van."""
    from llm_score import save

    conn = FakeConnection()
    answer = {"decision": "talán", "score": 5, "pros": ["SQL"], "cons": [], "missing": []}
    save(conn, "3038064", "claude-haiku-5-5", "v5-2d1d54b2", "medium", 1, answer, FakeUsage())
    sql, params = conn.statements[0]
    assert "on conflict (job_id, model, prompt_version, effort, run) do update set" in sql
    # Input tokens include the ones read from the cache.
    assert params[10] == 1000


def test_batch_waits_until_ended_then_stores_results(monkeypatch: pytest.MonkeyPatch) -> None:
    """A batch-pontozás percenként kérdez, amíg a batch véget nem ér, aztán eltárolja az eredményt."""
    statuses = ["in_progress", "in_progress", "ended"]
    text_block = SimpleNamespace(type="text", text='{"pros": [], "cons": [], "missing": [], "decision": "nem", "score": 2}')
    answer = SimpleNamespace(stop_reason="end_turn", usage=FakeUsage(), content=[text_block])

    class FakeBatches:
        """A client.messages.batches helyettesítője."""

        def create(self, requests: list[dict]) -> SimpleNamespace:
            """Visszaad egy batch-azonosítót."""
            return SimpleNamespace(id="batch_1")

        def retrieve(self, batch_id: str) -> SimpleNamespace:
            """Sorban visszaadja a statuses állapotait."""
            return SimpleNamespace(processing_status=statuses.pop(0))

        def results(self, batch_id: str) -> list[SimpleNamespace]:
            """Egy sikeres eredmény, a Batch API-nak megfelelő kérésazonosítóval."""
            result = SimpleNamespace(type="succeeded", message=answer)
            return [SimpleNamespace(custom_id="remoteok_1", result=result)]

    client = SimpleNamespace(messages=SimpleNamespace(batches=FakeBatches()))
    sleeps = []

    def fake_sleep(seconds: float) -> None:
        """Alvás helyett megjegyzi, mennyit aludt volna."""
        sleeps.append(seconds)

    monkeypatch.setattr(llm_score.time, "sleep", fake_sleep)
    conn = FakeConnection()
    posting = {"id": "remoteok:1", "title": "T", "company": None, "location": None, "place_label": None, "salary_info": None, "techs": None, "description": None}
    llm_score.score_batch(client, conn, [posting], "claude-haiku-5-5", "medium", 1, "RULES", "PROFILE", "v5-x", {})
    # Asked three times, waited twice.
    assert sleeps == [60, 60]
    # Stored under the real job id.
    assert conn.statements[0][1][0] == "remoteok:1"


# --- the daily run -------------------------------------------------------------


def test_not_yet_scored_skips_the_scored_ones() -> None:
    """A már pontozott hirdetések kimaradnak, a sorrend marad."""
    assert llm_score.not_yet_scored(["a", "b", "c"], ["b"]) == ["a", "c"]
    assert llm_score.not_yet_scored(["a"], ["a"]) == []


def test_daily_file_lists_scores_and_skipped_postings() -> None:
    """A napi fájl felsorolja a pontokat és a kihagyott hirdetéseket."""
    scores = {"3049577": ("nem", 3, ["3-5 év tapasztalat"])}
    content = llm_score.daily_file("2026-11-14", "v5-x--daily", scores, ["3049577", "3049999"])
    assert content == {
        "datum": "2026-11-14",
        "prompt": "v5-x--daily",
        "hiba": None,
        "allasok": [{"id": "3049577", "dontes": "nem", "pont": 3, "hianyzik": ["3-5 év tapasztalat"]}],
        "kihagyva": ["3049999"],
    }


def test_daily_file_after_an_error_keeps_the_error_text() -> None:
    """Hiba után a fájl megőrzi a hiba szövegét, és minden hirdetés kihagyottként szerepel."""
    content = llm_score.daily_file("2026-11-14", "v5-x--daily", {}, ["a"], "APIConnectionError: down")
    assert content["hiba"] == "APIConnectionError: down"
    assert content["allasok"] == []
    assert content["kihagyva"] == ["a"]
