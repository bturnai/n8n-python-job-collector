"""„Riport osszeallitasa” node: megírja a nap nyers álláslistáját, és frissíti az állapotot.

Az n8n csak gyűjt; az esti Claude Code-átnézés pontoz minden állást a valódi CV
alapján. Ezért minden állás pontozatlanul megy tovább (`score: null`,
`pontozatlan: true`), és minden begyűjtött állás látottnak jelölődik, hogy ne
gyűjtsük újra.

A kimeneti mezők, mindegyiket a következő node-ok írják fájlba:
  markdown       -> allasok_<dátum>.md    (rövid, embernek szóló jegyzet)
  jsonTartalom   -> allasok_<dátum>.json  (ezt olvassa az esti átnézés)
  latottTartalom -> latott.json           (a frissített duplikátumszűrő-állapot)
"""

from datetime import datetime

from common import day_str, dedupe_key, js_str, now_local, split_state, to_json

# We remember at most this many job IDs (and keys). Older ones are dropped,
# so the state file does not grow forever.
STATE_LIMIT = 3000


def add_new_values(old_values: list[str], new_values: list[str]) -> list[str]:
    """A régi értékek után fűzi az újakat, ismétlés nélkül.

    A sorrend megmarad, és csak a legújabb STATE_LIMIT érték marad meg.

    Parameters
    ----------
    old_values : list[str]
        Az eddig megjegyzett értékek, a legrégebbivel kezdve.
    new_values : list[str]
        A most hozzáadandó értékek.

    Returns
    -------
    list[str]
        Például add_new_values(["a", "b"], ["b", "c"]) → ["a", "b", "c"].
    """
    result = []
    # A set answers "is it already in?" quickly.
    already_added = set()
    all_values = old_values + new_values
    for value in all_values:
        if value not in already_added:
            result.append(value)
            already_added.add(value)
    # The last STATE_LIMIT items are the newest.
    return result[-STATE_LIMIT:]


def to_review_job(job: dict) -> dict:
    """Egy begyűjtött állást az esti átnézés formátumára hoz.

    A pontozási mezők üresek maradnak: az n8n csak gyűjt, az átnézés pontoz.

    Parameters
    ----------
    job : dict
        A begyűjtött állás.

    Returns
    -------
    dict
        Az állás az átnézés mezőneveivel; a hiányzó vagy None mezőkből "" vagy [] lesz.
    """
    return {
        "id": js_str(job.get("id")),
        "score": None,
        "verdict": "",
        "reason": "Elopontozas nincs - az esti atnezes ertekeli.",
        "gap": "",
        "title": job.get("title") or "",
        "company": job.get("company") or "",
        "location": job.get("location") or "",
        "placeLabel": job.get("placeLabel") or "",
        "url": job.get("url") or "",
        "salaryInfo": job.get("salaryInfo") or "",
        "forras": job.get("forras") or "profession.hu",
        "techs": job.get("techs") or "",
        "description": job.get("description") or "",
        # The posting's sections and tags (extract_text.py); [] for other sources.
        "requirements": job.get("requirements") or [],
        "tasks": job.get("tasks") or [],
        "nice_to_have": job.get("nice_to_have") or [],
        "offer": job.get("offer") or [],
        "tags": job.get("tags") or [],
    }


def find_stats(items: list[dict]) -> dict | None:
    """Megkeresi a dedupe node által továbbadott profession.hu-oldalstatisztikát.

    Parameters
    ----------
    items : list[dict]
        A node bemeneti elemei, az állapot nélkül.

    Returns
    -------
    dict | None
        Az első talált statisztika, vagy None.
    """
    for item in items:
        if item["json"].get("stats"):
            return item["json"]["stats"]
    return None


def source_alerts(stats: dict | None) -> list[str]:
    """Figyelmeztetéseket készít az esti diagnosztikának; átlagos napon üres.

    Új állás nélküli nap előfordul, de a találati oldalak mindig listáznak
    állásokat (kb. ezer kártya 80 oldalon). A nulla kártya azt jelenti, hogy az
    oldalak nem érkeztek meg: az oldal blokkolja a letöltést, vagy megváltozott a HTML-je.

    Parameters
    ----------
    stats : dict | None
        A profession.hu oldalstatisztikája, vagy None, ha nem jött.

    Returns
    -------
    list[str]
        A figyelmeztetések; üres lista, ha minden rendben.
    """
    if stats is None:
        return ["profession.hu: nincs adat a talalati oldalakrol (a letoltes vagy a feldolgozas elakadt)."]
    if stats.get("totalCards", 0) == 0:
        return ["profession.hu: 0 hirdetes a letoltott talalati oldalakon. Valoszinuleg blokkoljak a letoltest, vagy megvaltozott az oldal."]
    return []


def build_markdown(day: str, job_count: int, alerts: list[str] | tuple = ()) -> str:
    """Megírja a JSON-lista mellé mentett rövid jegyzetet.

    Parameters
    ----------
    day : str
        A nap, például "2026-11-16".
    job_count : int
        Az aznap begyűjtött állások száma.
    alerts : list[str] | tuple, optional
        A figyelmeztetések; mindegyik külön „Riasztas” sorba kerül.

    Returns
    -------
    str
        A jegyzet Markdown-szövege.
    """
    warning = ""
    for alert in alerts:
        warning += f"\n**Riasztas:** {alert}\n"
    if job_count > 0:
        return f"# Allasfigyelo - nyers lista\n\n**Datum:** {day}\n\n{job_count} uj hirdetes gyujtve. Az ertekelest az esti atnezes vegzi.\n{warning}"
    return f"# Allasfigyelo\n\n**Datum:** {day}\n\nNem volt uj hirdetes.\n{warning}"


def main(items: list[dict], now: datetime | None = None) -> list[dict]:
    """Összeállítja a napi álláslistát, a jegyzetet és a frissített állapotot.

    Parameters
    ----------
    items : list[dict]
        A mentett állapot és a futásban talált állások, n8n-elemekként.
    now : datetime | None, optional
        A mai dátum; csak a tesztek adják meg, hogy rögzített dátummal fussanak.

    Returns
    -------
    list[dict]
        Egy elem a fájlba írandó szövegekkel (markdown, jsonTartalom, latottTartalom)
        és a fájlnevekkel.
    """
    # 1. Separate the saved state from the jobs found in this run.
    state, rest = split_state(items)
    jobs = []
    for item in rest:
        job = item["json"]
        # The "no new job" marker of an earlier node is not a real job.
        if job.get("__empty"):
            continue
        jobs.append(job)

    # 2. Today's date.
    if now is None:
        now = now_local()
    day = day_str(now)

    # 3. The job list for the evening review.
    collected = []
    for job in jobs:
        collected.append(to_review_job(job))

    # 4. Remember every collected job, so the next run skips it.
    new_ids = []
    new_keys = []
    for job in jobs:
        if job.get("id"):
            new_ids.append(js_str(job.get("id")))
        key = dedupe_key(job.get("company"), job.get("title"))
        # "|" means both company and title were empty.
        if key != "|":
            new_keys.append(key)
    new_state = {
        "seenIds": add_new_values(state["seenIds"], new_ids),
        "seenKeys": add_new_values(state["seenKeys"], new_keys),
    }

    # 5. Did profession.hu deliver its pages? The evening diagnostics e-mails
    #    the alerts (since 2026-11-10; a blocked site went unnoticed for 10 days).
    stats = find_stats(rest)
    alerts = source_alerts(stats)
    card_count = None
    if stats:
        card_count = stats.get("totalCards")

    # 6. One output item. The next n8n nodes write each text field to a file.
    job_list = {
        "datum": day,
        "atnezett": len(collected),
        "hiba": False,
        "pontozatlan": True,
        "forrasok": {"profession.hu": {"talalatiKartyak": card_count}},
        "riasztasok": alerts,
        "allasok": collected,
    }
    output = {
        "markdown": build_markdown(day, len(collected), alerts),
        "datum": day,
        "filename": f"allasok_{day}.md",
        # hits, reviewed, talalatok: left over from the old version that scored jobs
        # inside n8n. Nothing reads them; they keep the output identical to the
        # JavaScript original until the switch-over is done.
        "hits": 0,
        "reviewed": 0,
        "talalatok": [],
        "hiba": False,
        "pontozatlan": True,
        "jsonFilename": f"allasok_{day}.json",
        "jsonTartalom": to_json(job_list),
        "latottTartalom": to_json(new_state),
    }
    return [{"json": output}]
