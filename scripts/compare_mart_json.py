"""Egyezésvizsgálat, amíg az esti átnézés a JSON-fájlról a martra áll át.

Egy nap JSON-fájljára Pythonban, külön alkalmazza a mart relevanciaszabályát, és
az eredményt összeveti az aznapi marts.mart_relevant_postings táblával. A szabály
(dbt/models/marts): teljesen remote, vagy bármilyen munkavégzés Budapest környékén.

Használat:
  python scripts/compare_mart_json.py DÁTUM ADATMAPPA      pl. 2026-10-29 ../allasfigyelo
Kilépési kód: 0, ha a két halmaz egyezik, 1, ha eltér.
"""

import json
import os
import pathlib
import sys

WORK_MODES = {
    "Tavmunka/Remote": "remote",
    "Hibrid/Home office": "hybrid",
    "Barmilyen (helyszini is)": "any",
}


def is_relevant(job: dict) -> bool:
    """A mart szabálya, újra megírva a JSON mezőiből.

    Parameters
    ----------
    job : dict
        Egy állás a napi JSON-fájlból.

    Returns
    -------
    bool
        True, ha az állás teljesen remote, vagy Budapest környéki.
    """
    location = job.get("location") or ""
    location = location.lower()
    budapest_area = "budapest" in location or location.startswith("pest megye")
    work_mode = WORK_MODES.get(job.get("placeLabel"))
    return work_mode == "remote" or budapest_area


def json_ids(path: pathlib.Path) -> set[str]:
    """A napi JSON-fájl releváns állásainak azonosítói.

    Parameters
    ----------
    path : pathlib.Path
        Az allasok_<nap>.json fájl.

    Returns
    -------
    set[str]
        A releváns állások azonosítói.
    """
    text = path.read_text(encoding="utf-8")
    daily = json.loads(text)
    ids = set()
    for job in daily["allasok"]:
        if is_relevant(job):
            ids.add(job["id"])
    return ids


def mart_ids(day: str) -> set[str]:
    """A mart adott napi releváns állásainak azonosítói.

    Parameters
    ----------
    day : str
        A nap, például "2026-10-29".

    Returns
    -------
    set[str]
        A marts.mart_relevant_postings azonosítói arra a napra.
    """
    # Imported here, not at the top: the GitHub test run installs only pytest.
    import psycopg

    database_url = os.environ.get("DATABASE_URL", "dbname=jobs")
    with psycopg.connect(database_url) as conn:
        rows = conn.execute("select job_id from marts.mart_relevant_postings where collected_on = %s", (day,)).fetchall()
    ids = set()
    for (job_id,) in rows:
        ids.add(job_id)
    return ids


def main(day: str, data_dir: str) -> int:
    """Összeveti egy nap JSON-fájlját a marttal, és kiírja az eltéréseket.

    Parameters
    ----------
    day : str
        A nap, például "2026-10-29".
    data_dir : str
        A napi fájlok mappája.

    Returns
    -------
    int
        0, ha a két halmaz egyezik; 1, ha eltér, vagy nincs JSON-fájl.
    """
    folder = pathlib.Path(data_dir)
    path = folder / f"allasok_{day}.json"
    if not path.exists():
        print(f"{day}: no JSON file")
        return 1
    from_json = json_ids(path)
    from_mart = mart_ids(day)
    if from_json == from_mart:
        print(f"{day}: match, {len(from_mart)} relevant postings in both")
        return 0
    print(f"{day}: DIFFERENCE, JSON {len(from_json)} vs mart {len(from_mart)}")
    only_in_json = from_json - from_mart
    for job_id in sorted(only_in_json):
        print(f"  only in JSON: {job_id}")
    only_in_mart = from_mart - from_json
    for job_id in sorted(only_in_mart):
        print(f"  only in mart: {job_id}")
    return 1


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    exit_code = main(sys.argv[1], sys.argv[2])
    sys.exit(exit_code)
