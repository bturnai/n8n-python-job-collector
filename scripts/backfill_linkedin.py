"""Egyszeri visszatöltés: a régi LinkedIn-értesítők állásai a raw.job_postings táblába.

2026-12-06 óta a levélmentő workflow a LinkedIn-leveleket a gyűjtő levelek/ mappájába is
menti, így az új LinkedIn-állások a napi futással kerülnek az adatbázisba. A régebbi
levelek csak a linkedin/ mappában (és a linkedin/feldolgozott/ mappában) vannak; ez a
szkript ezeket tölti be, egyszer.

Lépések:
  1. Minden mai nap ELŐTTI levélből kiolvassa az állásokat (mail_parse.parse_linkedin),
     és megtartja az adatos címűeket (ugyanaz a címszűrő, mint a napi gyűjtőben).
  2. Napok szerint betölti őket, collected_on = a levél napja. A mai napot kihagyja,
     mert a marts.mart_new_postings a legutolsó nap sorait mutatja: egy mai dátumú
     visszatöltött sor bekerülne a ma esti listába.
  3. A mai levelek a levelek/ mappába másolódnak "linkedin" forrással, így ma este
     a napi gyűjtő dolgozza fel őket, ahogy holnaptól minden LinkedIn-levelet.

A betöltés idempotens (ON CONFLICT DO NOTHING), a másolás pedig ugyanazt a fájlnevet
adja, amit a workflow adna, így a szkript többször is lefuttatható.

    python scripts/backfill_linkedin.py --dry-run    # csak számol, nem ír semmit
    python scripts/backfill_linkedin.py
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from datetime import date

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "nodes"))
sys.path.insert(0, str(ROOT / "scripts"))
import mail_parse
from load_postgres import INSERT, to_rows

DATA_DIR = ROOT.parent / "allasfigyelo"
LINKEDIN_DIR = DATA_DIR / "linkedin"
MAIL_DIR = DATA_DIR / "levelek"
SOURCE_FILE_PREFIX = "linkedin_backfill_"


def mail_files() -> list[pathlib.Path]:
    """A LinkedIn-levelek fájljai: a feldolgozottak és a még fel nem dolgozottak.

    Returns
    -------
    list[pathlib.Path]
        A fájlok, név szerint rendezve.
    """
    processed = list((LINKEDIN_DIR / "feldolgozott").glob("linkedin_*.json"))
    waiting = list(LINKEDIN_DIR.glob("linkedin_*.json"))
    files = processed + waiting
    files.sort()
    return files


def jobs_by_day(mails: list[dict], today: str) -> dict[str, list[dict]]:
    """A mai nap előtti levelek adatos állásai, napok szerint.

    Egy állás több levélben is szerepelhet; csak az első (legkorábbi) napjánál marad meg.

    Parameters
    ----------
    mails : list[dict]
        A mentett levelek (datum, szoveg, ...), a legkorábbival kezdve.
    today : str
        A mai nap, ÉÉÉÉ-HH-NN; az ezen a napon érkezett levelek kimaradnak.

    Returns
    -------
    dict[str, list[dict]]
        nap → az aznap először látott, adatos című állások.
    """
    seen_ids = set()
    days = {}
    for mail in mails:
        day = mail["datum"]
        if day >= today:
            continue
        for job in mail_parse.parse_linkedin(mail.get("szoveg") or ""):
            if job["id"] in seen_ids:
                continue
            seen_ids.add(job["id"])
            if mail_parse.DATA_TITLE_PATTERN.search(job["title"]) is None:
                continue
            if day not in days:
                days[day] = []
            days[day].append(job)
    return days


def copy_today(paths: list[pathlib.Path], today: str, dry_run: bool) -> int:
    """A mai LinkedIn-leveleket a levelek/ mappába másolja, "linkedin" forrással.

    A fájlnév ugyanaz marad: a két mentő node ugyanabból a tárgyból, érkezési időből és
    szövegelejből képzi, így ha a workflow később ugyanezt a levelet menti, felülírja.

    Parameters
    ----------
    paths : list[pathlib.Path]
        A LinkedIn-levelek fájljai.
    today : str
        A mai nap, ÉÉÉÉ-HH-NN.
    dry_run : bool
        Ha igaz, csak számol.

    Returns
    -------
    int
        Hány levelet másolt (vagy másolna).
    """
    copied = 0
    for path in paths:
        mail = json.loads(path.read_text(encoding="utf-8"))
        if mail["datum"] != today:
            continue
        mail["forras"] = "linkedin"
        if not dry_run:
            text = json.dumps(mail, ensure_ascii=False)
            (MAIL_DIR / path.name).write_text(text, encoding="utf-8")
        copied = copied + 1
    return copied


def main() -> None:
    """Betölti a régi LinkedIn-állásokat, és átmásolja a mai leveleket."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="only count, write nothing")
    args = parser.parse_args()
    today = date.today().isoformat()

    # Step 1: the jobs of the mails before today, by day.
    paths = mail_files()
    mails = []
    for path in paths:
        mails.append(json.loads(path.read_text(encoding="utf-8")))
    mails.sort(key=lambda mail: mail["datum"])
    days = jobs_by_day(mails, today)
    total = 0
    for day_jobs in days.values():
        total = total + len(day_jobs)
    print(f"{len(paths)} mails, {total} data jobs on {len(days)} days before {today}")

    # Step 2: into the database, one day at a time, with the mail's day as collected_on.
    if not args.dry_run:
        from llm_score import connect

        inserted = 0
        with connect() as conn:
            for day in sorted(days):
                daily = {"datum": day, "allasok": days[day]}
                rows = to_rows(daily, SOURCE_FILE_PREFIX + day)
                with conn.transaction(), conn.cursor() as cur:
                    for row in rows:
                        cur.execute(INSERT, row)
                        inserted = inserted + cur.rowcount
        print(f"inserted {inserted} rows ({total - inserted} were already there)")

    # Step 3: today's mails go to the collector's folder.
    copied = copy_today(paths, today, args.dry_run)
    print(f"{copied} mails of {today} copied to {MAIL_DIR.name}/")


if __name__ == "__main__":
    main()
