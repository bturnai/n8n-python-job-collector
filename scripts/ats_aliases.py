"""A config/ats_cegek.json cégneveiből elkészíti a dbt cégnév-táblát (dbt/seeds/company_aliases.csv).

Ugyanazt a céget a források másképp írják: a LinkedIn „Bosch Hungary”, a profession.hu
„Hiflylabs Zrt.”, az ATS-gyűjtő „Bosch”. A mart_new_postings ezzel a táblával
egységesíti a neveket, mielőtt a forrásokon át kiszűri ugyanazt az állást.

Minden cégnél két fajta sor van: maga a név („Bosch” → „Bosch”) és a mas_nevek
(„Bosch Hungary” → „Bosch”). Az alias kisbetűs, mert a dbt kisbetűsen hasonlít.

    python scripts/ats_aliases.py          # megírja a CSV-t
    python scripts/ats_aliases.py --check  # csak ellenőrzi, hogy naprakész-e (kilépési kód 1, ha nem)

A refresh_marts.sh minden este lefuttatja a dbt build előtt, így a config változása
(egy jóváhagyott új cég) a következő buildben már látszik.
"""

from __future__ import annotations

import csv
import io
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "ats_cegek.json"
SEED = ROOT / "dbt" / "seeds" / "company_aliases.csv"


def alias_rows(config: dict) -> list[tuple[str, str]]:
    """A cégnév-tábla sorai: (alias kisbetűvel, egységes név).

    Parameters
    ----------
    config : dict
        Az ats_cegek.json tartalma.

    Returns
    -------
    list[tuple[str, str]]
        Rendezve, ismétlés nélkül. Például
        [("bosch", "Bosch"), ("bosch hungary", "Bosch"), ...].
    """
    rows = set()
    for company in config["cegek"]:
        name = company["nev"]
        rows.add((name.strip().lower(), name))
        for other_name in company.get("mas_nevek") or []:
            rows.add((other_name.strip().lower(), name))
    result = list(rows)
    result.sort()
    return result


def csv_text(rows: list[tuple[str, str]]) -> str:
    """A sorok CSV-szövegként, fejléccel.

    Parameters
    ----------
    rows : list[tuple[str, str]]
        Az alias_rows() sorai.

    Returns
    -------
    str
        A CSV tartalma ("alias,company" fejléccel).
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["alias", "company"])
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue()


def main(argv: list[str]) -> int:
    """Megírja vagy ellenőrzi a cégnév-táblát.

    Parameters
    ----------
    argv : list[str]
        A parancssori argumentumok (--check).

    Returns
    -------
    int
        0, ha minden rendben; 1, ha --check-nél a CSV elavult.
    """
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    text = csv_text(alias_rows(config))
    if "--check" in argv:
        current = ""
        if SEED.exists():
            current = SEED.read_text(encoding="utf-8")
        if current != text:
            print(f"{SEED} is out of date: run python scripts/ats_aliases.py")
            return 1
        return 0
    SEED.write_text(text, encoding="utf-8")
    print(f"{SEED}: {text.count(chr(10)) - 1} aliases")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
