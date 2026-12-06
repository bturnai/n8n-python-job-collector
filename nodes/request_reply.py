"""„Kerelem mentese” node: elmenti az e-mail-válaszban küldött jelentkezési kérést.

A levél nyersen kerül mentésre; az esti feladat dönti el, melyik állásra
vonatkozik, ezért a válasznak nem kell kötött kulcsszavas formát követnie.
"""

from datetime import datetime

from common import day_str, iso_utc, js_hash, js_slice, js_str, now_local, to_json

TEXT_LIMIT = 8000


def mail_fingerprint(subject: str, date: str, text: str) -> str:
    """Rövid azonosítót számol a levélből; ugyanaz a levél mindig ugyanazt kapja.

    Az azonosító a fájlnévbe kerül, így a kétszer kézbesített levél a saját
    fájlját írja felül, és nem lesz belőle második kérés.

    Parameters
    ----------
    subject : str
        A levél tárgya.
    date : str
        A levél dátuma.
    text : str
        A levél szövege; csak az első 1000 egysége számít.

    Returns
    -------
    str
        8 hexadecimális jegyű hash.
    """
    text_start = js_slice(text, 0, 1000)
    return js_hash(subject + "|" + date + "|" + text_start)


def main(items: list[dict], now: datetime | None = None) -> list[dict]:
    """Minden beérkezett levélből egy kérésfájlt készít.

    Parameters
    ----------
    items : list[dict]
        Az IMAP-trigger levelei, n8n-elemekként.
    now : datetime | None, optional
        A mentés időpontja; csak a tesztek adják meg, hogy rögzített idővel fussanak.

    Returns
    -------
    list[dict]
        Levelenként egy elem: filename és tartalom (a kérés JSON-szövege).
    """
    if now is None:
        now = now_local()
    day = day_str(now)

    requests = []
    for item in items:
        mail = item["json"]
        subject = js_str(mail.get("subject"))
        text = js_str(mail.get("text"))
        date = js_str(mail.get("date"))
        mail_id = mail_fingerprint(subject, date, text)

        record = {
            # When it was requested.
            "kert": iso_utc(now),
            "datum": day,
            # Source: e-mail reply.
            "forras": "email-valasz",
            "targy": subject,
            "szoveg": js_slice(text, 0, TEXT_LIMIT),
            # Status: new.
            "allapot": "uj",
        }
        output = {
            "filename": f"kerelem_{day}_valasz_{mail_id}.json",
            "tartalom": to_json(record),
        }
        requests.append({"json": output})
    return requests
