"""„Duplikatumok kiszurese” node: kiszűri az egy futáson belüli duplikátumokat.

Ugyanaz az állás egy futásban kétszer is megjelenhet: két forrásból, vagy ugyanazon
az oldalon új azonosítóval újra feladva. A mentett `seenKeys` csak a korábbi
futásokat fedi le; ez a node a mostanit.

Két állás akkor ugyanaz, ha a cég és a cím egyezik (lásd a common.py `dedupe_key`
függvényét). Az elsőt tartja meg.
"""

from common import dedupe_key


def find_stats(items: list[dict]) -> dict | None:
    """Megkeresi a profession.hu oldalstatisztikáit.

    A szűrő node minden állására ráteszi őket (`stats`), vagy a „nincs új állás”
    jelzőre, ha nem talált újat.

    Parameters
    ----------
    items : list[dict]
        A node bemeneti elemei.

    Returns
    -------
    dict | None
        Az első talált statisztika, vagy None.
    """
    for item in items:
        if item["json"].get("stats"):
            return item["json"]["stats"]
    return None


def any_job_has_stats(jobs: list[dict]) -> bool:
    """Megmondja, hogy van-e statisztika legalább egy megtartott álláson.

    Parameters
    ----------
    jobs : list[dict]
        A megtartott állások, n8n-elemekként.

    Returns
    -------
    bool
        True, ha legalább egynek van `stats` mezője.
    """
    for job in jobs:
        if job["json"].get("stats"):
            return True
    return False


def main(items: list[dict]) -> list[dict]:
    """Megtartja minden cég–cím párból az első állást.

    Parameters
    ----------
    items : list[dict]
        Az összes forrás állásai, n8n-elemekként.

    Returns
    -------
    list[dict]
        A megtartott állások; ha egy sem maradt, egyetlen „nincs új állás” jelző.
    """
    keys_already_kept = set()
    kept_jobs = []
    stats = find_stats(items)

    for item in items:
        job = item["json"]

        # Skip the "no new job" marker: it is not a real job.
        if job.get("__empty"):
            continue

        key = dedupe_key(job.get("company"), job.get("title"))

        # "|" means both company and title were empty: nothing to compare by.
        if key == "|":
            continue
        if key in keys_already_kept:
            continue

        keys_already_kept.add(key)
        kept_jobs.append({"json": job})

    # An n8n node with no output stops the rest of the workflow, so instead of an
    # empty list we send a marker item that the next node recognises.
    if len(kept_jobs) == 0:
        marker = {"__empty": True}
        if stats is not None:
            marker["stats"] = stats
        return [{"json": marker}]

    # The report needs the page statistics to tell a quiet day from a blocked
    # site. If only the remote APIs brought jobs, no kept job carries them, so a
    # marker passes them on.
    if stats is not None and not any_job_has_stats(kept_jobs):
        kept_jobs.append({"json": {"__empty": True, "stats": stats}})
    return kept_jobs
