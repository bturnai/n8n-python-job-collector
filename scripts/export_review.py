"""Az esti átnézés bemenete az adatbázisból: napi_allasok_<nap>.json.

2026-11-16-ig az esti átnézés a gyűjtő JSON-fájlját olvasta (allasok_<nap>.json).
Most az aznapi releváns hirdetéseket a marts.mart_relevant_postings táblából kapja,
így minden forrás, ami az adatbázisba jut, egy helyen van (profession.hu, NoFluffJobs,
Indeed, később a LinkedIn és a cégek állásoldalai). A mezők a régi fájl neveit tartják,
így az átnézés utasításain alig kell változtatni.

    python scripts/export_review.py 2026-11-16 ../allasfigyelo

A napi LLM-pontszámok szándékosan NINCSENEK ebben a fájlban: az átnézés előbb maga
pontoz, és csak utána olvassa be az llm_pontok_<nap>.json-t (két független vélemény).
"""

from __future__ import annotations

import json
import os
import pathlib
import sys

# The work modes of the mart, back to the labels of the old JSON file.
PLACE_LABELS = {
    "remote": "Tavmunka/Remote",
    "hybrid": "Hibrid/Home office",
    "any": "Barmilyen (helyszini is)",
}


def review_item(row: tuple[str | None, ...]) -> dict[str, str | None]:
    """Egy hirdetést a régi JSON-fájl alakjára hoz.

    Parameters
    ----------
    row : tuple[str | None, ...]
        (job_id, title, company, location, work_mode, source, url, techs,
        description, salary_info), ahogy a main() lekérdezése adja.

    Returns
    -------
    dict[str, str | None]
        A hirdetés a régi mezőnevekkel, például
        {"id": "3051161", "title": "Business Analyst", ...,
        "placeLabel": "Hibrid/Home office", "forras": "profession.hu", ...}.
    """
    job_id, title, company, location, work_mode, source, url, techs, description, salary = row
    place = PLACE_LABELS.get(work_mode, "")
    # The old file had text in every field, so a missing value (None) becomes "".
    item = {
        "id": job_id,
        "title": title,
        "company": company or "",
        "location": location or "",
        "placeLabel": place,
        "url": url or "",
        "salaryInfo": salary or "",
        "forras": source,
        "techs": techs or "",
        "description": description or "",
    }
    return item


def review_file(day: str, rows: list[tuple[str | None, ...]], alerts: list[str]) -> dict[str, object]:
    """Összeállítja a teljes napi fájl tartalmát.

    Parameters
    ----------
    day : str
        A nap, például "2026-11-16".
    rows : list[tuple[str | None, ...]]
        A hirdetések sorai, ahogy a main() lekérdezése adja.
    alerts : list[str]
        A gyűjtő aznapi figyelmeztetései (riasztások).

    Returns
    -------
    dict[str, object]
        A fájl tartalma: datum, forras, riasztasok és allasok kulccsal.
    """
    postings = []
    for row in rows:
        item = review_item(row)
        postings.append(item)
    content = {
        "datum": day,
        "forras": "adatbazis",
        "riasztasok": alerts,
        "allasok": postings,
    }
    return content


def collector_alerts(data_dir: str | pathlib.Path, day: str) -> list[str]:
    """Kiolvassa a gyűjtő aznapi figyelmeztetéseit a saját fájljából.

    Parameters
    ----------
    data_dir : str | pathlib.Path
        A napi fájlok mappája (allasfigyelo).
    day : str
        A nap, például "2026-11-16".

    Returns
    -------
    list[str]
        A figyelmeztetések, például ["profession.hu: 0 hirdetes"]. Üres lista, ha
        a fájl nem létezik, vagy nincs benne figyelmeztetés.
    """
    # The collector's warnings are not in the database, only in its own daily file.
    folder = pathlib.Path(data_dir)
    path = folder / f"allasok_{day}.json"
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    daily = json.loads(text)
    alerts = daily.get("riasztasok")
    if not alerts:
        return []
    return alerts


def main(day: str, data_dir: str) -> int:
    """Megírja egy nap napi_allasok_<nap>.json fájlját az adatbázisból.

    Parameters
    ----------
    day : str
        A nap, például "2026-11-16".
    data_dir : str
        A napi fájlok mappája; ide kerül az új fájl.

    Returns
    -------
    int
        A program kilépési kódja: 0, ha sikerült.
    """
    # Imported here, not at the top: the GitHub test run installs only pytest,
    # and the tests import this file.
    import psycopg

    database_url = os.environ.get("DATABASE_URL", "dbname=jobs")
    with psycopg.connect(database_url) as conn:
        rows = conn.execute(
            """
            select
                m.job_id,
                m.title,
                m.company,
                m.location,
                m.work_mode,
                m.source,
                m.url,
                m.techs_raw,
                m.description,
                r.salary_info
            from
                marts.mart_relevant_postings m
            join
                raw.job_postings r
            on
                r.id = m.job_id
            where
                m.collected_on = %s
            order by
                m.source,
                m.company,
                m.title
            """, (day,)).fetchall()

    alerts = collector_alerts(data_dir, day)
    content = review_file(day, rows, alerts)

    folder = pathlib.Path(data_dir)
    path = folder / f"napi_allasok_{day}.json"
    json_text = json.dumps(content, ensure_ascii=False, indent=1)
    path.write_text(json_text, encoding="utf-8")

    posting_count = len(content["allasok"])
    print(f"wrote {path.name}: {posting_count} postings")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    exit_code = main(sys.argv[1], sys.argv[2])
    sys.exit(exit_code)
