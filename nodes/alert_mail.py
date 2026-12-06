"""„Ertesito level kimentese” node (LinkedIn-, NoFluffJobs- és Indeed-értesítők): nyersen elmenti a leveleket.

Úgy működik, mint a linkedin_mail.py: az IMAP-trigger átadja a levelet, ez a node
egy JSON-fájlt készít belőle az `allasfigyelo/levelek/` mappába. A 21:30-as gyűjtő
beolvassa ezeket a fájlokat, és kiveszi belőlük az állásokat (mail_parse.py). A
nyers levél megőrzése miatt egy feldolgozási hiba később javítható, és a levél
újraolvasható.

Ugyanaz a levél → ugyanaz a fájlnév, így a kétszer kézbesített levél a saját
fájlját írja felül.

Egy kimeneti fájlnév például: "indeed_2026-11-14_4c1d2e3f.json"

A LinkedIn-levelek 2026-12-06 óta ide is bekerülnek, nem csak a linkedin_mail.py
mappájába: azt a 21:40-es Claude-feladat olvassa és üríti, ezt a gyűjtő.
"""

from datetime import datetime

from common import day_str, js_hash, js_slice, js_str, mail_html, now_local, sender_address, to_json

FINGERPRINT_TEXT_LENGTH = 2000
# An Indeed alert with 23 jobs is about 18 000 characters of text; a
# NoFluffJobs alert is about 25 000 characters of HTML. Room for more jobs.
TEXT_LIMIT = 60000
HTML_LIMIT = 60000


def source_of(sender: str) -> str:
    """Megmondja, melyik állásoldal küldte az értesítőt.

    Parameters
    ----------
    sender : str
        A feladó e-mail-címe.

    Returns
    -------
    str
        "linkedin", "nofluffjobs", "indeed", vagy "egyeb" (ezt a feldolgozó kihagyja). Például
        source_of("jobalerts-noreply@linkedin.com") → "linkedin",
        source_of("notifications@nofluffjobs.com") → "nofluffjobs",
        source_of("donotreply@jobalert.indeed.com") → "indeed".
    """
    sender = sender.lower()
    if "linkedin" in sender:
        return "linkedin"
    if "nofluffjobs" in sender:
        return "nofluffjobs"
    if "indeed" in sender:
        return "indeed"
    return "egyeb"


def main(items: list[dict], now: datetime | None = None) -> list[dict]:
    """Minden értesítő levélből egy mentendő fájlt készít.

    Parameters
    ----------
    items : list[dict]
        Az IMAP-trigger levelei, n8n-elemekként.
    now : datetime | None, optional
        A mentés dátuma; csak a tesztek adják meg, hogy rögzített dátummal fussanak.

    Returns
    -------
    list[dict]
        Levelenként egy elem: filename és tartalom (a levél JSON-szövege).
    """
    if now is None:
        now = now_local()
    day = day_str(now)

    saved_mails = []
    for item in items:
        mail = item["json"]
        subject = js_str(mail.get("subject"))
        text = js_str(mail.get("text"))
        received = ""
        if mail.get("date"):
            received = str(mail["date"])
        sender = sender_address(mail.get("from"))
        source = source_of(sender)

        text_start = js_slice(text, 0, FINGERPRINT_TEXT_LENGTH)
        fingerprint = js_hash(subject + "|" + received + "|" + text_start)

        html = mail_html(mail)
        record = {
            "datum": day,
            "forras": source,
            # Received.
            "erkezett": received,
            # Sender.
            "felado": sender,
            "targy": subject,
            "szoveg": js_slice(text, 0, TEXT_LIMIT),
            "html": js_slice(html, 0, HTML_LIMIT),
        }
        output = {
            "filename": f"{source}_{day}_{fingerprint}.json",
            "tartalom": to_json(record),
        }
        saved_mails.append({"json": output})
    return saved_mails
