"""Egyezés a JavaScript-node-okkal, rögzített éles adatokon.

A fixture-ök a `scripts/extract_fixtures.py`-ból jönnek, és valódi letöltött
hirdetéseket és e-maileket tartalmaznak, ezért nincsenek a repóban; nélkülük a
tesztek kimaradnak. Minden teszt ugyanazt a bemenetet adja a Python-node-nak, amit a
JavaScript-node kapott (az új workflow összefésült elemformájára átalakítva), és
ugyanazt a kimenetet várja.
"""

import json
import pathlib
from datetime import datetime

import dedupe
import extract_text
import filter_new
import linkedin_mail
import pytest
import report
import request_click
import search_urls
from common import TZ

REAL = pathlib.Path(__file__).parent / "fixtures" / "real"
STATE_FILE = REAL / "allasfigyelo_staticdata_2026-10-17.json"
# 372: test copy started from the current state. 366: the 2026-10-16 production
# run; the current state is its result, so its input is that minus its additions.
COLLECTOR_RUNS = ["allastesztdock1_372", "allasfigyelo0001_366"]

# The fields extract_text.py adds since 2026-11-18 (lists).
NEW_FIELDS = ["requirements", "tasks", "nice_to_have", "offer", "tags"]


def load(name: str) -> dict:
    """Beolvas egy rögzített futást; ha nincs meg, a teszt kimarad.

    Parameters
    ----------
    name : str
        A fixture neve kiterjesztés nélkül, pl. "allasfigyelo0001_366".

    Returns
    -------
    dict
        A rögzített futás.
    """
    path = REAL / f"{name}.json"
    if not path.exists():
        pytest.skip(f"real fixture {path.name} not present")
    return json.loads(path.read_text())


def current_state() -> dict:
    """A duplikátumszűrő 2026-10-17-i éles állapota; ha nincs meg, a teszt kimarad.

    Returns
    -------
    dict
        {"seenIds": [...], "seenKeys": [...]}.
    """
    if not STATE_FILE.exists():
        pytest.skip("state fixture not present")
    return json.loads(STATE_FILE.read_text())["global"]


def pre_run_state(name: str, run: dict) -> dict:
    """Az állapot a futás előtt.

    A 366-os futás eredménye a mostani állapot, ezért a bemenete a mostani állapot
    a futás által hozzáadott elemek nélkül.

    Parameters
    ----------
    name : str
        A futás neve.
    run : dict
        A rögzített futás.

    Returns
    -------
    dict
        Az állapot a futás előtt.
    """
    state = current_state()
    if name == "allastesztdock1_372":
        return state
    added = run["nodes"]["Duplikatumok kiszurese"]["output"]
    n_ids = 0
    for item in added:
        if item["json"].get("id"):
            n_ids += 1
    return {"seenIds": state["seenIds"][:-n_ids], "seenKeys": state["seenKeys"][: -len(added)]}


def state_item(state: dict) -> dict:
    """Az állapot n8n-elemként, ahogy a Latott-lista JSON node átadja.

    Parameters
    ----------
    state : dict
        Az állapot.

    Returns
    -------
    dict
        Az n8n-elem.
    """
    return {"json": {"data": state}}


def outputs(run: dict, node: str) -> list[dict]:
    """Egy node összes rögzített kimenete.

    Parameters
    ----------
    run : dict
        A rögzített futás.
    node : str
        A node neve.

    Returns
    -------
    list[dict]
        Az n8n-elemek.
    """
    return run["all_outputs"][node]


def merge_by_position(left: list[dict], right: list[dict]) -> list[dict]:
    """Két elemlista pozíció szerinti összefésülése, mint az n8n Merge node-ja.

    Parameters
    ----------
    left : list[dict]
        Az első bemenet elemei.
    right : list[dict]
        A második bemenet elemei; azonos kulcsnál ezek nyernek.

    Returns
    -------
    list[dict]
        Az összefésült elemek; a rövidebb lista hossza számít.
    """
    merged = []
    for a, b in zip(left, right):
        fields = dict(a["json"])
        fields.update(b["json"])
        merged.append({"json": fields})
    return merged


def as_json(items: list[dict]) -> list[dict]:
    """Az n8n-elemek json része.

    Parameters
    ----------
    items : list[dict]
        Az n8n-elemek.

    Returns
    -------
    list[dict]
        A json mezők.
    """
    result = []
    for item in items:
        result.append(item["json"])
    return result


@pytest.fixture(params=COLLECTOR_RUNS)
def collector(request: pytest.FixtureRequest) -> tuple[str, dict, dict]:
    """A gyűjtő egy rögzített futása, a futás előtti állapottal.

    Parameters
    ----------
    request : pytest.FixtureRequest
        A param a futás neve.

    Returns
    -------
    tuple[str, dict, dict]
        (név, futás, állapot a futás előtt).
    """
    run = load(request.param)
    return request.param, run, pre_run_state(request.param, run)


def test_search_urls(collector: tuple[str, dict, dict]) -> None:
    """A keresési URL-ek a rögzített kulcsszavakra ugyanazok."""
    _, run, _ = collector
    recorded = as_json(outputs(run, "Keresesi URL-ek"))
    # The recorded runs predate the keywords added later; compare only the old ones.
    old_keywords = set()
    for item in recorded:
        old_keywords.add(item["keyword"])
    current = []
    for item in as_json(search_urls.main([])):
        if item["keyword"] in old_keywords:
            current.append(item)
    assert current == recorded


def test_filter_new(collector: tuple[str, dict, dict]) -> None:
    """Az új állások szűrése ugyanazt adja."""
    _, run, state = collector
    pages = merge_by_position(outputs(run, "Keresesi URL-ek"), outputs(run, "Talalati oldalak letoltese"))
    result = filter_new.main([state_item(state)] + pages)
    assert as_json(result) == as_json(outputs(run, "Uj allasok szurese"))


def test_extract_text(collector: tuple[str, dict, dict]) -> None:
    """A szövegkinyerés a szándékos eltérésektől eltekintve ugyanazt adja."""
    _, run, _ = collector
    jobs = merge_by_position(outputs(run, "Uj allasok szurese"), outputs(run, "Reszletes oldal letoltese"))
    new = extract_text.main(jobs)
    recorded = outputs(run, "Hirdetes-szoveg kinyerese")
    # Intended differences:
    # - since 2026-11-13 the recorded (old) description is the first 2200 characters of
    #   the page text; the new one runs to the end of the posting. So one is always the
    #   start of the other.
    # - since 2026-11-18 `techs` holds profession.hu's tags ("PYTHON, SQL") instead of
    #   300 characters of text, and the sections and tags are new fields.
    # The job card fields are identical.
    assert len(new) == len(recorded)
    for new_item, old_item in zip(new, recorded):
        new_job = dict(new_item["json"])
        old_job = dict(old_item["json"])
        new_text = new_job.pop("description")
        old_text = old_job.pop("description")
        new_job.pop("techs")
        old_job.pop("techs")
        for field in NEW_FIELDS:
            assert isinstance(new_job.pop(field), list)
        assert new_job == old_job
        one_starts_the_other = new_text.startswith(old_text) or old_text.startswith(new_text)
        assert one_starts_the_other


def test_dedupe(collector: tuple[str, dict, dict]) -> None:
    """A duplikátumszűrés a statisztika-jelölőtől eltekintve ugyanazt adja."""
    _, run, _ = collector
    result = dedupe.main(outputs(run, "Forrasok egyesitese"))
    # Intentional difference (2026-11-10): the page statistics are passed on in
    # an extra marker when no kept job carries them. Drop it before comparing.
    has_jobs_too = len(result) > 1
    kept = []
    for item in result:
        is_extra_marker = item["json"].get("__empty") and has_jobs_too
        if not is_extra_marker:
            kept.append(item)
    assert as_json(kept) == as_json(outputs(run, "Duplikatumok kiszurese"))


def test_report(collector: tuple[str, dict, dict]) -> None:
    """A riport a szándékos kiegészítésektől eltekintve ugyanaz, és az állapot is egyezik."""
    name, run, state = collector
    expected = outputs(run, "Riport osszeallitasa")[0]["json"]
    run_day = datetime.strptime(expected["datum"], "%Y-%m-%d").replace(hour=21, tzinfo=TZ)
    items = [state_item(state)] + outputs(run, "Duplikatumok kiszurese")
    result = report.main(items, now=run_day)[0]["json"]

    new_state = json.loads(result.pop("latottTartalom"))
    # Intentional difference (2026-11-10): the list also reports the page
    # statistics and alerts. Remove them before comparing with the original.
    # (The recorded input comes from the old dedupe, which dropped the statistics.)
    # Intentional difference (2026-11-18): every job also has the section fields.
    listing = json.loads(result["jsonTartalom"])
    listing.pop("riasztasok")
    listing.pop("forrasok")
    for job in listing["allasok"]:
        for field in NEW_FIELDS:
            job.pop(field)
    result["jsonTartalom"] = report.to_json(listing)
    result["markdown"] = result["markdown"].split("\n**Riasztas:**")[0]
    assert result == expected
    if name == "allasfigyelo0001_366":
        # The production state after this run is exactly what n8n stored.
        assert new_state == current_state()


def test_recorded_run_reaches_report_without_alert(collector: tuple[str, dict, dict]) -> None:
    """Egy rendes rögzített napon nincs riasztás."""
    # The new dedupe passes the page statistics on, so a normal recorded day
    # (result pages full of jobs) must not raise an alert.
    _, run, state = collector
    deduped = dedupe.main(outputs(run, "Forrasok egyesitese"))
    out = report.main([state_item(state)] + deduped)[0]["json"]
    listing = json.loads(out["jsonTartalom"])
    assert listing["riasztasok"] == []
    assert listing["forrasok"]["profession.hu"]["talalatiKartyak"] > 0


def test_linkedin_mail() -> None:
    """A LinkedIn-levél mentése ugyanazt adja."""
    run = load("linkedinmail0001_374")
    node = run["nodes"]["Level kimentese"]
    day = node["output"][0]["json"]["filename"].split("_")[1]
    now = datetime.strptime(day, "%Y-%m-%d").replace(hour=12, tzinfo=TZ)
    assert as_json(linkedin_mail.main(node["input"], now=now)) == as_json(node["output"])


def test_request_click() -> None:
    """A jelentkezési kérelem rögzítése ugyanazt adja."""
    run = load("kerelem0000001_380")
    node = run["nodes"]["Kerelem rogzitese"]
    expected = node["output"][0]["json"]
    kert = json.loads(expected["tartalom"])["kert"]
    now = datetime.fromisoformat(kert).astimezone(TZ)
    assert as_json(request_click.main(node["input"], now=now)) == [expected]
