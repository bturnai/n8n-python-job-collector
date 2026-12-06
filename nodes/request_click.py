"""„Kerelem rogzitese” node: rögzíti az egy kattintással küldött jelentkezési kérést.

A napi e-mailben minden állásnál van egy „Ezt kérem” gomb, ami megnyitja az n8n
webhookot, az állással a lekérdezési paraméterekben (id, cim, ceg, url). A
kérésfájlt az esti dokumentum-előkészítő feladat veszi fel.
"""

import re
from datetime import datetime

from common import clock_str, day_str, iso_utc, js_slice, js_str, now_local, to_json

# The job ID goes into a file name, so only these characters are kept.
UNSAFE_ID_CHARACTERS = re.compile(r"[^A-Za-z0-9_-]")
MAX_ID_LENGTH = 40


def clean_job_id(raw_id: str | int | None) -> str:
    """Fájlnévben is biztonságossá teszi az állásazonosítót.

    Parameters
    ----------
    raw_id : str | int | None
        Az azonosító a gomb lekérdezési paraméteréből.

    Returns
    -------
    str
        Például clean_job_id("44/79?<x>") → "4479x"; clean_job_id(None) → "ismeretlen".
    """
    job_id = js_str(raw_id)
    if job_id == "":
        # "Unknown."
        job_id = "ismeretlen"
    job_id = UNSAFE_ID_CHARACTERS.sub("", job_id)
    return js_slice(job_id, 0, MAX_ID_LENGTH)


def main(items: list[dict], now: datetime | None = None) -> list[dict]:
    """A webhook kéréséből egy kérésfájlt és a visszaigazoló oldal adatait készíti.

    Parameters
    ----------
    items : list[dict]
        A webhook egyetlen eleme; a gomb paraméterei a "query" alatt vannak.
    now : datetime | None, optional
        A kattintás időpontja; csak a tesztek adják meg, hogy rögzített idővel fussanak.

    Returns
    -------
    list[dict]
        Egy elem: filename, tartalom (a kérés JSON-szövege), pozicio és ceg.
    """
    # 1. The webhook delivers one item; the button's parameters are in "query".
    query = {}
    if len(items) > 0:
        first_item = items[0]["json"]
        if first_item.get("query"):
            query = first_item["query"]

    # 2. Time of the click.
    if now is None:
        now = now_local()
    day = day_str(now)

    # 3. The request record that the evening task reads.
    job_id = clean_job_id(query.get("id"))
    record = {
        # When it was requested.
        "kert": iso_utc(now),
        "datum": day,
        # Source: the one-click button.
        "forras": "egykattintas",
        "jobId": job_id,
        "pozicio": js_str(query.get("cim")),
        "ceg": js_str(query.get("ceg")),
        "url": js_str(query.get("url")),
        # Status: new.
        "allapot": "uj",
    }

    # 4. One output item. The next n8n nodes save `tartalom` as `filename`, and
    #    use `pozicio` and `ceg` on the confirmation page.
    clock = clock_str(now)
    output = {
        "filename": f"kerelem_{day}_{clock}_{job_id}.json",
        "tartalom": to_json(record),
        "pozicio": record["pozicio"],
        "ceg": record["ceg"],
    }
    return [{"json": output}]
