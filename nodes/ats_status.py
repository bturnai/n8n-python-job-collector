"""„ATS-statusz” node: a diagnosztikának fájlba írja, mit hozott ma az ATS-gyűjtő.

Bemenet: az ats_parse kimenete; minden elemen ugyanaz az "atsStatusz" lista van,
cégenként egy sorral (kérések, hibák, összes és magyar állás, címszűrő után, új).
Kimenet: egy elem, amelyet a következő node-ok az allapot/ats_<nap>.json fájlba írnak:

    {"datum": "2026-12-15", "cegek": [{"ceg": "Bosch", "rendszer": "smartrecruiters",
     "keresek": 3, "hibak": [], "osszes": 146, "magyar": 146, "cimszuro_utan": 9,
     "uj": 2, "tobbOldalKell": false}, ...]}

Az esti diagnosztika ezekből a fájlokból látja, ha egy cég hibát ad, vagy napok óta
0 magyar állást hoz (megváltozott a végpont vagy a tábla neve).
"""

from datetime import datetime

from common import day_str, now_local, to_json


def main(items: list[dict], now: datetime | None = None) -> list[dict]:
    """Elkészíti a napi ATS-státuszfájl tartalmát.

    Parameters
    ----------
    items : list[dict]
        Az ats_parse kimenete, n8n-elemekként.
    now : datetime | None, optional
        A mai dátum; csak a tesztek adják meg, hogy rögzített dátummal fussanak.

    Returns
    -------
    list[dict]
        Egy elem: filename és tartalom (a fájl JSON-szövege).
    """
    if now is None:
        now = now_local()
    day = day_str(now)

    # Every item carries the same list, so the first one is enough.
    statuses = []
    for item in items:
        found = item["json"].get("atsStatusz")
        if isinstance(found, list):
            statuses = found
            break

    content = {"datum": day, "cegek": statuses}
    output = {"filename": f"ats_{day}.json", "tartalom": to_json(content)}
    return [{"json": output}]
