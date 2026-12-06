"""Betölti a napi állásfájlokat (allasok_ÉÉÉÉ-HH-NN.json) változatlanul a PostgreSQL-be.

Minden hirdetésből egy raw.job_postings-sor lesz (sql/001_create_raw_job_postings.sql).
A betöltés idempotens: a táblában már szereplő hirdetés (azonos id) kimarad, így egy
fájl duplikátumok nélkül újra betölthető. Minden fájl egy tranzakció.

Használat:
  python scripts/load_postgres.py FÁJL [FÁJL ...]
  python scripts/load_postgres.py MAPPA        a MAPPA összes allasok_*.json fájlja, a legrégebbivel kezdve
  DATABASE_URL="dbname=jobs host=localhost" python scripts/load_postgres.py FÁJL

Egy egész mappa éjszakai betöltése olcsó, és magától helyrehozza magát: a már
betöltött fájlok kimaradnak, egy kihagyott nap (alvó gép, leállt adatbázis) pedig pótlódik.

Alapértelmezett kapcsolat: dbname=jobs a helyi szerveren.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import sys
from datetime import datetime
from typing import TYPE_CHECKING

# Only for the type hints: psycopg is not installed in the GitHub test run.
if TYPE_CHECKING:
    from psycopg import Connection

# Half of a UTF-16 surrogate pair, e.g. an emoji cut in two by the collector's
# 2200-character limit on descriptions. Not valid UTF-8, so PostgreSQL rejects it.
LONE_SURROGATE = re.compile(r"[\ud800-\udfff]")
REPLACEMENT_CHARACTER = "�"

INSERT = """
INSERT INTO raw.job_postings
    (id, source, title, company, location, place_label, url, salary_info,
     techs, description, collected_on, source_file, payload)
VALUES
    (%(id)s, %(source)s, %(title)s, %(company)s, %(location)s, %(place_label)s, %(url)s,
     %(salary_info)s, %(techs)s, %(description)s, %(collected_on)s, %(source_file)s,
     %(payload)s)
ON CONFLICT (id) DO NOTHING
"""


def clean(obj: object) -> object:
    """A rekord minden szövegében U+FFFD-re cseréli a fél emojikat.

    Parameters
    ----------
    obj : object
        Szöveg, szótár, lista, vagy bármilyen más JSON-érték.

    Returns
    -------
    object
        Ugyanaz az érték, a fél emojik helyén U+FFFD-vel.
    """
    if isinstance(obj, str):
        return LONE_SURROGATE.sub(REPLACEMENT_CHARACTER, obj)
    if isinstance(obj, dict):
        result = {}
        for key, value in obj.items():
            result[key] = clean(value)
        return result
    if isinstance(obj, list):
        result = []
        for value in obj:
            result.append(clean(value))
        return result
    return obj


def non_empty(job: dict, key: str) -> object:
    """Egy mező értéke, de az üres szövegből és a None-ból NULL (None) lesz.

    Parameters
    ----------
    job : dict
        Egy állás a napi fájlból.
    key : str
        A mező neve.

    Returns
    -------
    object
        A mező értéke, vagy None.
    """
    value = job.get(key)
    if value == "" or value is None:
        return None
    return value


def to_rows(daily: dict, source_file: str) -> list[dict]:
    """Egy napi fájlt táblasorokká alakít.

    Parameters
    ----------
    daily : dict
        A napi fájl tartalma (datum, allasok).
    source_file : str
        A fájl neve; a source_file oszlopba kerül.

    Returns
    -------
    list[dict]
        Hirdetésenként egy sor, oszlopnév szerint.
    """
    rows = []
    for raw_job in daily["allasok"]:
        job = clean(raw_job)
        row = {
            "id": job["id"],
            "source": job["forras"],
            "title": job["title"],
            "company": non_empty(job, "company"),
            "location": non_empty(job, "location"),
            "place_label": non_empty(job, "placeLabel"),
            "url": non_empty(job, "url"),
            "salary_info": non_empty(job, "salaryInfo"),
            "techs": non_empty(job, "techs"),
            "description": non_empty(job, "description"),
            "collected_on": daily["datum"],
            "source_file": source_file,
            "payload": json.dumps(job, ensure_ascii=False),
        }
        rows.append(row)
    return rows


def load_file(conn: Connection, path: pathlib.Path) -> tuple[int, int]:
    """Betölti egy fájl hirdetéseit.

    Parameters
    ----------
    conn : Connection
        Nyitott kapcsolat a jobs adatbázishoz.
    path : pathlib.Path
        A napi fájl.

    Returns
    -------
    tuple[int, int]
        Hány sor került be újonnan, és hány volt már bent.
    """
    text = path.read_text(encoding="utf-8")
    daily = json.loads(text)
    rows = to_rows(daily, path.name)
    inserted = 0
    with conn.transaction(), conn.cursor() as cur:
        for row in rows:
            cur.execute(INSERT, row)
            inserted += cur.rowcount
    skipped = len(rows) - inserted
    return inserted, skipped


def expand(args: list[str]) -> list[pathlib.Path]:
    """A megadott fájlok; egy mappa helyett az allasok_*.json fájljai, dátum szerint rendezve.

    Parameters
    ----------
    args : list[str]
        Fájlok és mappák a parancssorból.

    Returns
    -------
    list[pathlib.Path]
        A betöltendő fájlok.
    """
    paths = []
    for arg in args:
        path = pathlib.Path(arg)
        if path.is_dir():
            daily_files = path.glob("allasok_*.json")
            paths.extend(sorted(daily_files))
        else:
            paths.append(path)
    return paths


def main(args: list[str]) -> None:
    """Betölti a megadott fájlokat, és kiírja, mennyi került be.

    Parameters
    ----------
    args : list[str]
        Fájlok és mappák a parancssorból.
    """
    # Imported here, not at the top: the GitHub test run installs only pytest,
    # and the tests import this file.
    import psycopg

    dsn = os.environ.get("DATABASE_URL", "dbname=jobs")
    total_inserted = 0
    total_skipped = 0
    print(f"--- {datetime.now():%Y-%m-%d %H:%M:%S}")
    with psycopg.connect(dsn) as conn:
        for path in expand(args):
            inserted, skipped = load_file(conn, path)
            total_inserted += inserted
            total_skipped += skipped
            if inserted:
                print(f"{path.name}: {inserted} inserted, {skipped} already present")
    print(f"Total: {total_inserted} inserted, {total_skipped} already present")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1:])
