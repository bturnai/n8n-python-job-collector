"""Újra letölti azokat a profession.hu-hirdetéseket, amelyek szövege 2200 karakternél elvágódott.

2026-11-13-ig a gyűjtő csak minden hirdetés első 2200 karakterét tartotta meg, és
a hirdetések negyede elvesztette az elvárásai egy részét. A még elérhető hirdetések
újra letölthetők, és az új gyűjtőkóddal (nodes/extract_text.py) olvashatók.

A tárolt szöveg csak akkor cserélődik, ha az új szöveg eleje: akkor ugyanaz a
hirdetés, és az új szöveg csak a levágott részt teszi hozzá. Ha a hirdetést
szerkesztették vagy levették, a tárolt szöveg marad.

    python scripts/refetch_texts.py            # másodpercenként egy kérés, kb. 8 perc
"""

import pathlib
import sys
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "nodes"))
import extract_text
from llm_score import connect

USER_AGENT = "allasfigyelo/1.0 (+https://github.com/bturnai/n8n-python-job-collector)"
# Texts this long or longer were cut by the old collector.
CUT_LENGTH = 2190
# Be gentle with the site.
PAUSE_SECONDS = 1


def is_longer_version(old_text: str, new_text: str) -> bool:
    """Megmondja, hogy az új szöveg ugyanaz a hirdetés-e, csak hosszabb.

    A régi gyűjtő 2200 UTF-16 egységnél vágott, ami emojit is kettévághatott; a
    betöltő aztán kicserélte a sérült utolsó karaktert. Ezért az utolsó 2 karakter
    nem számít.

    Parameters
    ----------
    old_text : str
        A tárolt, elvágott szöveg.
    new_text : str
        Az újonnan letöltött szöveg.

    Returns
    -------
    bool
        Például is_longer_version("Feladatok: SQL, Pyt", "Feladatok: SQL, Python, Excel") → True.
    """
    if len(new_text) <= len(old_text):
        return False
    old_start = old_text[:-2]
    return new_text.startswith(old_start)


def download_text(url: str) -> str:
    """Letölti egy állásoldal hirdetésszövegét, ugyanúgy olvasva, mint a napi gyűjtő.

    Parameters
    ----------
    url : str
        Az állásoldal címe.

    Returns
    -------
    str
        A hirdetés leírása.
    """
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    response = urllib.request.urlopen(request, timeout=20)
    html = response.read().decode("utf-8", "replace")
    item = {"json": {"id": "refetch", "data": html}}
    jobs = extract_text.main([item])
    return jobs[0]["json"]["description"]


def main() -> None:
    """Végigmegy az elvágott hirdetéseken, és ahol lehet, kicseréli a szövegüket."""
    with connect() as conn:
        rows = conn.execute(
            """select id, payload->>'url', description from raw.job_postings
               where source = 'profession.hu' and length(description) >= %s
               order by collected_on desc""",
            (CUT_LENGTH,),
        ).fetchall()
        print(f"{len(rows)} cut postings to try", flush=True)

        replaced = 0
        unchanged = 0
        failed = 0
        for job_id, url, old_text in rows:
            try:
                new_text = download_text(url)
            except OSError:
                # Taken down, timeout or network error (all are OSError subclasses).
                failed += 1
                time.sleep(PAUSE_SECONDS)
                continue

            if is_longer_version(old_text, new_text):
                conn.execute("update raw.job_postings set description = %s where id = %s", (new_text, job_id))
                conn.commit()
                replaced += 1
            else:
                # Edited, taken down (an empty page), or not longer.
                unchanged += 1
            time.sleep(PAUSE_SECONDS)

        print(f"replaced: {replaced} | kept (not the same text or not longer): {unchanged} | could not download: {failed}")


if __name__ == "__main__":
    main()
