"""„ATS-leiras kinyerese” node: a részlet-válaszból kiolvassa az állás teljes leírását.

Bemenet: az ats_parse állásai, mindegyik a saját részlet-válaszával (pozíció szerint
párosítva). Kimenet: ugyanazok az állások a gyűjtő közös formájában, "description"-nel
és a hirdetés nyilvános címével az "url"-ben.

Hol van a leírás:
  greenhouse       "content": HTML, egyszer még HTML-kódolva (&lt;p&gt;)
  lever            "descriptionPlain", a "lists" (cím + HTML-lista) és az "additionalPlain"
  smartrecruiters  "jobAd.sections": jobDescription, qualifications, additionalInformation (HTML)
  workday          "jobPostingInfo.jobDescription" (HTML); a helyszín is itt pontos

Ha a részlet nem jött meg (például 429 vagy Cloudflare-ellenőrzés), az állás leírás
nélkül megy tovább; a diagnosztika az üres leírású ATS-állásokat jelzi.

Az n8n-sandboxban egy node csak a common.py-t importálhatja, ezért a HTML-ből szöveg
függvény itt külön szerepel (a nodes/extract_text.py html_to_lines-ának rövidebb párja).
"""

import html
import json
import re

from common import js_str

# A tag that ends a line: <br>, </p>, </li>, </div>, </h1>-</h6>.
LINE_BREAK_TAG = re.compile(r"<br\s*/?>|</(p|li|div|h[1-6]|tr)>", re.IGNORECASE)
ANY_TAG = re.compile(r"<[^>]+>")
BULLET_AT_START = re.compile(r"^[•·▪◦‣●○■□➢►\-*–]+\s*")

# A posting this long is complete; longer ones are mostly company boilerplate.
MAX_DESCRIPTION = 20000

# Workday shows "2 Locations" (or nothing) in the list; the detail has the real place.
SEVERAL_PLACES = re.compile(r"^\d+ Locations?$", re.IGNORECASE)

# The fields the evening review and the database read (report.py, load_postgres.py).
OUTPUT_FIELDS = ["id", "title", "company", "location", "placeLabel", "url", "salaryInfo", "techs", "description", "forras"]


def html_to_text(part: str) -> str:
    """Egy HTML-darabot sima szöveggé alakít, soronként egy bekezdéssel vagy listaelemmel.

    Parameters
    ----------
    part : str
        A HTML-darab.

    Returns
    -------
    str
        Például "<p>SQL &amp; Python</p><ul><li>dbt</li></ul>" → "SQL & Python\\ndbt".
    """
    text = LINE_BREAK_TAG.sub("\n", part)
    text = ANY_TAG.sub(" ", text)
    text = html.unescape(text)
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"\s+", " ", line)
        line = line.strip()
        line = BULLET_AT_START.sub("", line)
        if line != "":
            lines.append(line)
    return "\n".join(lines)


def greenhouse_description(answer: dict) -> str:
    """A Greenhouse-részlet leírása.

    Parameters
    ----------
    answer : dict
        A részlet-válasz JSON-ja.

    Returns
    -------
    str
        A leírás szövege.
    """
    # The content is HTML encoded once more: "&lt;p&gt;" -> "<p>".
    page = html.unescape(js_str(answer.get("content")))
    return html_to_text(page)


def lever_description(answer: dict) -> str:
    """A Lever-részlet leírása: bevezető, a listák a címükkel, a záró rész.

    Parameters
    ----------
    answer : dict
        A részlet-válasz JSON-ja.

    Returns
    -------
    str
        A leírás szövege.
    """
    parts = [js_str(answer.get("descriptionPlain")).strip()]
    for block in answer.get("lists") or []:
        parts.append(js_str(block.get("text")).strip())
        parts.append(html_to_text(js_str(block.get("content"))))
    parts.append(js_str(answer.get("additionalPlain")).strip())
    kept = []
    for part in parts:
        if part != "":
            kept.append(part)
    return "\n".join(kept)


def smartrecruiters_description(answer: dict) -> str:
    """A SmartRecruiters-részlet leírása, a cégbemutató nélkül.

    Parameters
    ----------
    answer : dict
        A részlet-válasz JSON-ja.

    Returns
    -------
    str
        A leírás szövege.
    """
    sections = (answer.get("jobAd") or {}).get("sections") or {}
    parts = []
    for name in ["jobDescription", "qualifications", "additionalInformation"]:
        section = sections.get(name) or {}
        text = html_to_text(js_str(section.get("text")))
        if text != "":
            parts.append(text)
    return "\n".join(parts)


def workday_description(answer: dict) -> str:
    """A Workday-részlet leírása.

    Parameters
    ----------
    answer : dict
        A részlet-válasz JSON-ja.

    Returns
    -------
    str
        A leírás szövege.
    """
    info = answer.get("jobPostingInfo") or {}
    return html_to_text(js_str(info.get("jobDescription")))


def workday_location(answer: dict) -> str:
    """A Workday-részlet helyszínei egy szövegben.

    Parameters
    ----------
    answer : dict
        A részlet-válasz JSON-ja.

    Returns
    -------
    str
        Például "Budapest; Debrecen", vagy "", ha nincs megadva.
    """
    info = answer.get("jobPostingInfo") or {}
    places = []
    if info.get("location"):
        places.append(js_str(info["location"]))
    for place in info.get("additionalLocations") or []:
        places.append(js_str(place))
    return "; ".join(places)


def needs_workday_location(location: str | None) -> bool:
    """Igaz, ha a Workday-lista nem adott pontos helyszínt.

    Parameters
    ----------
    location : str | None
        A helyszín a listából.

    Returns
    -------
    bool
        Például "" → True, "2 Locations" → True, "Budapest" → False.
    """
    if not location:
        return True
    return SEVERAL_PLACES.match(location) is not None


def description_of(system: str, answer: dict) -> str:
    """A rendszernek megfelelő olvasóval kiolvassa a leírást.

    Parameters
    ----------
    system : str
        greenhouse, lever, smartrecruiters vagy workday.
    answer : dict
        A részlet-válasz JSON-ja.

    Returns
    -------
    str
        A leírás, legfeljebb MAX_DESCRIPTION karakter; ismeretlen rendszernél "".
    """
    text = ""
    if system == "greenhouse":
        text = greenhouse_description(answer)
    elif system == "lever":
        text = lever_description(answer)
    elif system == "smartrecruiters":
        text = smartrecruiters_description(answer)
    elif system == "workday":
        text = workday_description(answer)
    return text[:MAX_DESCRIPTION]


def read_detail(fields: dict) -> dict | None:
    """Kiolvassa a részlet-válasz JSON-ját.

    Parameters
    ----------
    fields : dict
        Egy elem json része (data: a válasz szövege; error, ha a letöltés nem sikerült).

    Returns
    -------
    dict | None
        A válasz JSON-ja, vagy None, ha nincs vagy nem olvasható.
    """
    if fields.get("error") is not None:
        return None
    text = fields.get("data")
    if isinstance(text, dict):
        return text
    if not text:
        return None
    try:
        answer = json.loads(text)
    except ValueError:
        return None
    if not isinstance(answer, dict):
        return None
    return answer


def main(items: list[dict]) -> list[dict]:
    """Kitölti az állások leírását a részlet-válaszokból.

    Parameters
    ----------
    items : list[dict]
        Az állások a részlet-válaszaikkal, n8n-elemekként.

    Returns
    -------
    list[dict]
        Az állások a gyűjtő közös formájában; a „nincs új állás” jelző változatlanul.
    """
    output = []
    for item in items:
        fields = item["json"]

        # The "no new job" marker: the dedupe node drops it.
        if fields.get("__empty"):
            output.append({"json": {"__empty": True}})
            continue

        job = {}
        for name in OUTPUT_FIELDS:
            job[name] = fields.get(name)
        # The public job link instead of the API address used for the download.
        job["url"] = fields.get("allasUrl") or ""

        answer = read_detail(fields)
        if answer is None:
            job["description"] = ""
        else:
            job["description"] = description_of(fields.get("rendszer") or "", answer)
            if fields.get("rendszer") == "workday" and needs_workday_location(job["location"]):
                job["location"] = workday_location(answer)
        output.append({"json": job})
    return output
