"""„Level kimentese” node (LinkedIn-állásértesítők): minden értesítő levelet nyersen elment.

Az elemzést később egy Claude Code-feladat végzi; ez a node csak menti a levelet.
Az IMAP-trigger nem jelöli olvasottnak a leveleket, ezért minden újraindítás után
újra kézbesíti őket. A fájlnév ezért a levél tartalmából készül: ugyanaz a levél
mindig ugyanazt a nevet kapja, és felülíródik, nem duplikálódik.
"""

from datetime import datetime

from common import day_str, js_hash, js_slice, js_str, mail_html, now_local, sender_address, to_json

# Length limits for the stored parts of the mail.
FINGERPRINT_TEXT_LENGTH = 2000
TEXT_LIMIT = 20000
HTML_LIMIT = 60000


def main(items: list[dict], now: datetime | None = None) -> list[dict]:
    """Minden levélből egy mentendő fájlt készít.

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

        # Same mail -> same fingerprint -> same file name (see the module docstring).
        text_start = js_slice(text, 0, FINGERPRINT_TEXT_LENGTH)
        fingerprint = js_hash(subject + "|" + received + "|" + text_start)

        html = mail_html(mail)
        record = {
            "datum": day,
            # Received.
            "erkezett": received,
            # Sender.
            "felado": sender_address(mail.get("from")),
            "targy": subject,
            "szoveg": js_slice(text, 0, TEXT_LIMIT),
            "html": js_slice(html, 0, HTML_LIMIT),
        }
        output = {
            "filename": f"linkedin_{day}_{fingerprint}.json",
            "tartalom": to_json(record),
        }
        saved_mails.append({"json": output})
    return saved_mails
