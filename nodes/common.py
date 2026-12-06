"""Közös segédfüggvények az n8n Python Code node-jaihoz.

Az n8n natív Python-futtatója minden Code node-ot homokozóban futtat: nincs fájl-
és hálózati hozzáférés, nincs osztály, és csak az engedélyezett standard
könyvtárbeli modulok importálhatók. Egy node más fájlt sem importálhat, ezért a
`scripts/sync.py` feltöltés előtt ezt a modult bemásolja minden node kódjába.

Miért utánoz néhány függvény JavaScriptet
-----------------------------------------
Ezek a node-ok JavaScript-eredetiket váltanak ki. A mentett állapotot (`seenIds`,
`seenKeys`) és az e-mail-fájlneveket az a JavaScript-kód állította elő, ezért a
Pythonnak pontosan ugyanazokat a kulcsokat és neveket kell adnia, különben a régi
állások újnak látszanának, és az e-mailek kétszer mentődnének. Két ponton tér el
a JavaScript a Pythontól:

1. Szöveghossz. A JavaScript a szöveget UTF-16 „kódegységekben” számolja. A
   legtöbb karakter 1 egység, de egy emoji, például a 😀, 2. A Python karaktert
   számol, neki a 😀 1. Ha a szövegben emoji van, a 2000 karakterre vágás vagy a
   hash más eredményt ad.
2. Szóközök. A JavaScript `\\s`-e és `trim()`-je kicsit más szóköz-karaktereket
   fogad el, mint a Python.

Az alábbi függvények a JavaScript-eredményt adják.
"""

import json
import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Budapest")


# ---------------------------------------------------------------------------
# Dates and times
# ---------------------------------------------------------------------------
# strftime() would be the usual way to format dates, but it imports the `time`
# module internally, which the sandbox blocks. So dates are formatted by hand.
# (The TZ environment variable has no effect in the sandbox either, so the time
# zone is always given explicitly.)


def now_local() -> datetime:
    """Visszaadja a pontos budapesti időt.

    Returns
    -------
    datetime
        A mostani időpont Europe/Budapest időzónában.
    """
    return datetime.now(TZ)


def day_str(moment: datetime) -> str:
    """Az időpont napja ÉÉÉÉ-HH-NN alakban.

    Parameters
    ----------
    moment : datetime
        Az időpont.

    Returns
    -------
    str
        Például 2026-10-17 21:30 → "2026-10-17". A `:02d` legalább 2 jegyet jelent,
        elöl nullával kiegészítve.
    """
    return f"{moment.year:04d}-{moment.month:02d}-{moment.day:02d}"


def clock_str(moment: datetime) -> str:
    """Az időpont órája, perce és másodperce elválasztó nélkül.

    Parameters
    ----------
    moment : datetime
        Az időpont.

    Returns
    -------
    str
        Például 21:30:05 → "213005".
    """
    return f"{moment.hour:02d}{moment.minute:02d}{moment.second:02d}"


def iso_utc(moment: datetime) -> str:
    """Az időpont UTC-ben, a JavaScript toISOString() alakjában.

    Parameters
    ----------
    moment : datetime
        Az időpont, időzónával.

    Returns
    -------
    str
        UTC idő ezredmásodpercekkel, a végén „Z”. Például budapesti
        2026-10-17 21:30:05.123 (UTC+2) → "2026-10-17T19:30:05.123Z".
    """
    utc = moment.astimezone(UTC)
    milliseconds = utc.microsecond // 1000
    day = day_str(utc)
    return f"{day}T{utc.hour:02d}:{utc.minute:02d}:{utc.second:02d}.{milliseconds:03d}Z"


# ---------------------------------------------------------------------------
# Values as text
# ---------------------------------------------------------------------------


def js_str(value: str | float | bool | None) -> str:
    """Szöveggé alakít egy értéket úgy, ahogy a JavaScript String(value || '').

    Parameters
    ----------
    value : str | int | float | bool | None
        Az átalakítandó érték.

    Returns
    -------
    str
        Az „üresszerű” értékekből "" lesz. Például: None → "", 0 → "",
        "abc" → "abc", 12.0 → "12", True → "true".
    """
    if value is None or value is False or value == "" or value == 0:
        return ""
    if value is True:
        return "true"
    if isinstance(value, float) and value.is_integer():
        # JavaScript prints 12.0 as "12".
        whole_number = int(value)
        return str(whole_number)
    return str(value)


# ---------------------------------------------------------------------------
# Whitespace, the JavaScript way
# ---------------------------------------------------------------------------
# The characters JavaScript treats as whitespace: tab, newline, the usual space,
# the non-breaking space ( ), several typographic spaces, and the byte order
# mark (﻿). Python's own list differs slightly (e.g. it includes \u0085).
JS_WHITESPACE = "\t\n\v\f\r    -     　﻿"
JS_WHITESPACE_RUN = re.compile("[" + JS_WHITESPACE + "]+")
# Whitespace at the start (^) or at the very end (\Z) of the text.
WHITESPACE_AT_START = "^[" + JS_WHITESPACE + "]+"
WHITESPACE_AT_END = "[" + JS_WHITESPACE + "]+\\Z"
JS_WHITESPACE_AT_ENDS = re.compile(WHITESPACE_AT_START + "|" + WHITESPACE_AT_END)


def collapse_ws(text: str) -> str:
    """Minden szóközsorozatot egyetlen szóközre cserél.

    Parameters
    ----------
    text : str
        A szöveg.

    Returns
    -------
    str
        Például "a \\n\\t b" → "a b".
    """
    return JS_WHITESPACE_RUN.sub(" ", text)


def js_trim(text: str) -> str:
    """Levágja a szóközöket a szöveg mindkét végéről.

    Parameters
    ----------
    text : str
        A szöveg.

    Returns
    -------
    str
        Például "  a b  " → "a b".
    """
    return JS_WHITESPACE_AT_ENDS.sub("", text)


# ---------------------------------------------------------------------------
# Text length, the JavaScript way (UTF-16 code units)
# ---------------------------------------------------------------------------


def has_only_simple_characters(text: str) -> bool:
    """Megmondja, hogy nincs-e a szövegben 2 UTF-16 egységes karakter (emoji és hasonló).

    Az ilyen szöveg hossza JavaScriptben és Pythonban ugyanannyi, ezért rá a
    szokásos Python-műveletek használhatók.

    Parameters
    ----------
    text : str
        A szöveg.

    Returns
    -------
    bool
        True, ha minden karakter 1 UTF-16 egység.
    """
    for character in text:
        if ord(character) > 0xFFFF:
            return False
    return True


def to_utf16_units(text: str) -> list[int]:
    """UTF-16 kódegységek listájává alakítja a szöveget.

    Parameters
    ----------
    text : str
        A szöveg.

    Returns
    -------
    list[int]
        A kódegységek. Például to_utf16_units("a😀") → [97, 55357, 56832]
        (az „a” 1 egység, a 😀 2).
    """
    data = text.encode("utf-16-le", "surrogatepass")
    units = []
    # Each unit is 2 bytes; "le" (little-endian) means the low byte comes first.
    for i in range(0, len(data), 2):
        low_byte = data[i]
        high_byte = data[i + 1]
        units.append(low_byte + high_byte * 256)
    return units


def from_utf16_units(units: list[int]) -> str:
    """Az UTF-16 kódegységekből visszaállítja a szöveget (a to_utf16_units fordítottja).

    Parameters
    ----------
    units : list[int]
        A kódegységek.

    Returns
    -------
    str
        A szöveg. Például [97, 55357, 56832] → "a😀".
    """
    data = bytearray()
    for unit in units:
        data.append(unit % 256)
        data.append(unit // 256)
    # "surrogatepass" allows half an emoji, which slicing can produce.
    raw_bytes = bytes(data)
    return raw_bytes.decode("utf-16-le", "surrogatepass")


def js_slice(text: str, start: int, end: int | None = None) -> str:
    """Kivág egy szövegrészt úgy, ahogy a JavaScript text.slice(start, end), UTF-16 egységekben.

    Parameters
    ----------
    text : str
        A szöveg.
    start : int
        Az első megtartott egység sorszáma.
    end : int | None, optional
        Az első már el nem tartott egység sorszáma. Ha None, a szöveg végéig.

    Returns
    -------
    str
        A kivágott rész. Például js_slice("ab😀c", 0, 4) → "ab😀" (a 😀 2 egység).
    """
    if has_only_simple_characters(text):
        return text[start:end]
    units = to_utf16_units(text)
    return from_utf16_units(units[start:end])


def js_index_of(text: str, needle: str) -> int:
    """Megkeresi a needle első előfordulását, úgy, ahogy a JavaScript text.indexOf(needle).

    Parameters
    ----------
    text : str
        A szöveg, amiben keres.
    needle : str
        A keresett részlet.

    Returns
    -------
    int
        A pozíció UTF-16 egységekben, vagy -1, ha nincs benne. Például
        js_index_of("😀 SQL", "SQL") → 3 (a Python find()-ja 2-t mondana).
    """
    position = text.find(needle)
    if position < 0:
        return -1
    units_before = 0
    for character in text[:position]:
        if ord(character) > 0xFFFF:
            units_before += 2
        else:
            units_before += 1
    return units_before


def js_hash(text: str) -> str:
    """A JavaScript-változat fájlnevekben használt rövid hashe (djb2, XOR-ral).

    5381-ről indul; minden UTF-16 egységnél: szorzás 33-mal, 32 bit megtartása,
    XOR az egységgel.

    Parameters
    ----------
    text : str
        A szöveg.

    Returns
    -------
    str
        8 hexadecimális jegy. Például js_hash("") → "00001505" (5381 hexában).
    """
    value = 5381
    for unit in to_utf16_units(text):
        # Keep 32 bits, as JavaScript's >>> 0 did.
        value = (value * 33) % 4294967296
        value = value ^ unit
    # 08x: hexadecimal, at least 8 digits, 0-padded.
    return f"{value:08x}"


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------
# After slicing, a text can end in half an emoji (a "lone surrogate").
LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def escape_surrogate(match: re.Match[str]) -> str:
    """Egy fél emojit a JavaScript által írt \\uXXXX alakra hoz.

    Parameters
    ----------
    match : re.Match[str]
        A LONE_SURROGATE egy találata.

    Returns
    -------
    str
        Például "\\ud83d".
    """
    code = ord(match.group())
    return f"\\u{code:04x}"


def to_json(value: dict | list) -> str:
    """JSON-szöveggé alakít egy értéket úgy, ahogy a JavaScript JSON.stringify(value, null, 2).

    Parameters
    ----------
    value : dict | list
        Az átalakítandó érték.

    Returns
    -------
    str
        Behúzott JSON-szöveg.
    """
    text = json.dumps(value, ensure_ascii=False, indent=2)
    # JavaScript escapes half emoji; Python would write them raw, which then
    # fails when the text is saved as UTF-8.
    return LONE_SURROGATE.sub(escape_surrogate, text)


# ---------------------------------------------------------------------------
# Job helpers
# ---------------------------------------------------------------------------


def dedupe_key(company: str | None, title: str | None) -> str:
    """Az a kulcs, amely a forrásokon át megtalálja ugyanazt az állást: "cég|cím".

    Parameters
    ----------
    company : str | None
        A cég neve.
    title : str | None
        Az állás címe.

    Returns
    -------
    str
        Kisbetűs kulcs, egyszeres szóközökkel. Például
        dedupe_key("Acme  Kft.", "Data Analyst") → "acme kft.|data analyst".
    """
    company_text = js_str(company).lower()
    title_text = js_str(title).lower()
    key = company_text + "|" + title_text
    return js_trim(collapse_ws(key))


def decode_entities(text: str | None) -> str:
    """A gyakori HTML-entitásokat visszaalakítja karakterekké.

    Parameters
    ----------
    text : str | None
        A szöveg.

    Returns
    -------
    str
        Például "R&amp;D" → "R&D".
    """
    # The order matters ("&amp;nbsp;" gives a different result in another order),
    # so it matches the original version exactly.
    text = js_str(text)
    text = text.replace("&amp;", "&")
    text = text.replace("&quot;", '"')
    text = text.replace("&#039;", "'")
    text = text.replace("&#39;", "'")
    text = text.replace("&lt;", "<")
    text = text.replace("&gt;", ">")
    text = text.replace("&nbsp;", " ")
    return text


def split_state(items: list[dict]) -> tuple[dict, list[dict]]:
    """Szétválasztja a mentett duplikátumszűrő-állapotot a többi bemeneti elemtől.

    A workflow beolvassa a `latott.json`-t, és még egy elemként a node bemenetéhez
    adja. Az „Extract from File” node a fájl tartalmát a "data" alá teszi:
        {"json": {"data": {"seenIds": [...], "seenKeys": [...]}}}

    Parameters
    ----------
    items : list[dict]
        A node összes bemeneti eleme.

    Returns
    -------
    tuple[dict, list[dict]]
        Az állapot ({"seenIds": [...], "seenKeys": [...]}) és a többi elem.
    """
    state = {"seenIds": [], "seenKeys": []}
    other_items = []
    for item in items:
        fields = item.get("json", {})

        # The state may be under "data" (from the file node) or directly in the item.
        if isinstance(fields.get("data"), dict):
            content = fields["data"]
        else:
            content = fields

        if "seenIds" in content or "seenKeys" in content:
            seen_ids = content.get("seenIds") or []
            seen_keys = content.get("seenKeys") or []
            state = {"seenIds": list(seen_ids), "seenKeys": list(seen_keys)}
        else:
            other_items.append(item)
    return state, other_items


# ---------------------------------------------------------------------------
# E-mails from the IMAP trigger
# ---------------------------------------------------------------------------


def sender_address(sender: dict | str | None) -> str:
    """Kiolvassa a feladó e-mail-címét az IMAP node "from" mezőjéből.

    A mező általában így néz ki:
    {"value": [{"address": "jobs@linkedin.com"}], "text": "..."}.

    Parameters
    ----------
    sender : dict | str | None
        A "from" mező.

    Returns
    -------
    str
        A feladó címe, a "text" mező, vagy "[object Object]", ha egyik sincs.
    """
    if not isinstance(sender, dict):
        return js_str(sender)

    addresses = sender.get("value") or []
    if len(addresses) > 0:
        first = addresses[0]
        if isinstance(first, dict) and first.get("address"):
            return first["address"]
    if sender.get("text"):
        return sender["text"]
    # The original JavaScript printed an unknown object like this; kept for identical output.
    return "[object Object]"


def mail_html(mail: dict) -> str:
    """A levél HTML-változata; az IMAP node textHtml-nek vagy html-nek hívja.

    Parameters
    ----------
    mail : dict
        Egy levél az IMAP node kimenetéből.

    Returns
    -------
    str
        A levél HTML-je, vagy "", ha nincs.
    """
    if mail.get("textHtml"):
        return js_str(mail["textHtml"])
    return js_str(mail.get("html"))
