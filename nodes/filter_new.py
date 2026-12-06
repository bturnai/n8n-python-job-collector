"""„Uj allasok szurese” node: a profession.hu találati oldalaiból álláskártyákat készít.

Bemenet: a duplikátumszűrő állapota, és letöltött találati oldalanként egy elem.
Minden oldal-elem a HTML-t (`data`) és az azt kérő keresési elemet (`placeLabel`)
együtt hordozza, így egy állás megtartja a helyszínszűrőt, ahol megtalálták.

Azokat az állásokat tartja meg, amelyeket még nem látott (azonosító vagy cég|cím
szerint), és amelyek címe adatosnak tűnik. Legfeljebb MAX_NEW megy tovább a
részletes oldal letöltésére.
"""

import re

from common import decode_entities, dedupe_key, split_state

# A title counts as data-related if it contains any of these words.
# \b is a word boundary: "\bml\b" matches "ML engineer" but not "HTML".
# re.ASCII: JavaScript's \b only knows English letters, so in "éML" it still
# finds "ML". Without re.ASCII, Python would treat "é" as a letter and miss it.
DATA_TITLE_PATTERN = re.compile(
    r"(data|adat|analy|analit|scien|machine learning|\bml\b|\bbi\b|business intelligence|python|\bsql\b|report|riport)",
    re.IGNORECASE | re.ASCII,
)

# Safety limit, not a daily quota: a normal day brings far fewer new jobs. It
# matters only if the seen-jobs state (latott.json) is lost and every listing
# looks new: then it stops the run from downloading hundreds of detail pages
# (1.2 seconds apart) and the evening review from receiving hundreds of jobs.
MAX_NEW = 50

# Every job on a result page is one <li class="advertisement-result-list-item" ...>
# element; the part in brackets captures its attributes (data-prof-id="..." etc.).
JOB_CARD_PATTERN = re.compile(r'<li class="advertisement-result-list-item"([^>]*)>')


def read_attribute(attributes: str, name: str) -> str:
    """Kiolvassa egy HTML-attribútum értékét.

    Parameters
    ----------
    attributes : str
        Egy HTML-elem attribútumai szövegként.
    name : str
        Az attribútum neve.

    Returns
    -------
    str
        Az érték, vagy "", ha nincs ilyen attribútum. Például
        read_attribute('data-prof-id="123" data-link="/x"', "data-prof-id") → "123".
    """
    match = re.search(name + r'="([^"]*)"', attributes)
    if match:
        return match.group(1)
    return ""


def first_attribute(attributes: str, name: str, fallback_name: str) -> str:
    """Mint a read_attribute, de ha az első név üres, a másodikat próbálja.

    Parameters
    ----------
    attributes : str
        Egy HTML-elem attribútumai szövegként.
    name : str
        Az elsőként keresett attribútum.
    fallback_name : str
        A tartalék attribútum.

    Returns
    -------
    str
        Az első nem üres érték, vagy "".
    """
    value = read_attribute(attributes, name)
    if value == "":
        value = read_attribute(attributes, fallback_name)
    return value


def get_page_html(fields: dict) -> str:
    """Visszaadja a letöltött oldal HTML-jét.

    Parameters
    ----------
    fields : dict
        Egy oldal-elem json része; a HTML a `data` alatt van, néhány HTTP-node-verziónál a `body` alatt.

    Returns
    -------
    str
        A HTML, vagy "", ha egyik mező sincs kitöltve.
    """
    if fields.get("data"):
        return fields["data"]
    if fields.get("body"):
        return fields["body"]
    return ""


def parse_job_card(attributes: str, place_label: str) -> dict | None:
    """Egy kártya attribútumaiból felépít egy állást.

    Parameters
    ----------
    attributes : str
        A kártya <li> elemének attribútumai.
    place_label : str
        A helyszínszűrő címkéje, amivel az oldalt lekérték.

    Returns
    -------
    dict | None
        Az állás mezői, vagy None, ha a kártyán nincs link.
    """
    raw_title = first_attribute(attributes, "data-item-name", "data-prof-name")
    title = decode_entities(raw_title)
    # Some titles end with a stray "}" from the page's markup.
    title = title.removesuffix("}")

    raw_link = read_attribute(attributes, "data-link")
    link = decode_entities(raw_link)
    if link == "":
        return None

    raw_location = read_attribute(attributes, "data-location-id")
    location = decode_entities(raw_location)
    company = read_attribute(attributes, "data-affiliation")
    category = read_attribute(attributes, "data-category1")
    salary = read_attribute(attributes, "data-item-variant")
    return {
        "id": first_attribute(attributes, "data-prof-id", "data-item-id"),
        "title": title,
        "company": decode_entities(company),
        # "Budapest_V." -> "Budapest V."
        "location": location.replace("_", " "),
        "category": decode_entities(category),
        "salaryInfo": decode_entities(salary),
        "placeLabel": place_label,
        "url": link,
    }


def is_new_data_job(job: dict, seen_ids: set[str], seen_keys: set[str]) -> bool:
    """Megmondja, hogy új-e az állás, és adatos-e a címe.

    Parameters
    ----------
    job : dict
        Az állás a parse_job_card kimenetéből.
    seen_ids : set[str]
        A korábbi futásokban látott azonosítók.
    seen_keys : set[str]
        A korábbi futásokban látott cég|cím kulcsok.

    Returns
    -------
    bool
        True, ha még nem gyűjtöttük, és a címe adatos.
    """
    if job["id"] in seen_ids:
        return False
    key = dedupe_key(job["company"], job["title"])
    if key in seen_keys:
        return False
    title_is_data = DATA_TITLE_PATTERN.search(job["title"]) is not None
    return title_is_data


def main(items: list[dict]) -> list[dict]:
    """Kiválogatja a találati oldalakról az új, adatos állásokat.

    Parameters
    ----------
    items : list[dict]
        A mentett állapot és a letöltött találati oldalak, n8n-elemekként.

    Returns
    -------
    list[dict]
        Legfeljebb MAX_NEW új állás, mindegyiken az oldalstatisztikával; ha egy sincs,
        egyetlen „nincs új állás” jelző.
    """
    # 1. Separate the saved state from the downloaded pages.
    state, pages = split_state(items)
    seen_ids = set(state["seenIds"])
    seen_keys = set(state["seenKeys"])

    # 2. Collect every job card from every page. A job can show up on several
    #    pages (it matches several keywords); only its first appearance is kept.
    jobs_by_id = {}
    total_cards = 0
    for page in pages:
        html = get_page_html(page["json"])
        place_label = page["json"].get("placeLabel") or ""

        for card_match in JOB_CARD_PATTERN.finditer(html):
            total_cards += 1
            attributes = card_match.group(1)

            job_id = first_attribute(attributes, "data-prof-id", "data-item-id")
            if job_id == "" or job_id in jobs_by_id:
                continue

            job = parse_job_card(attributes, place_label)
            if job is not None:
                jobs_by_id[job_id] = job

    # 3. Keep the new, data-related jobs, at most MAX_NEW of them.
    all_jobs = list(jobs_by_id.values())
    new_jobs = []
    for job in all_jobs:
        if is_new_data_job(job, seen_ids, seen_keys):
            new_jobs.append(job)
    selected = new_jobs[:MAX_NEW]

    stats = {
        # Cards on all pages, repeats included.
        "totalCards": total_cards,
        "unique": len(all_jobs),
        "fresh": len(new_jobs),
        "selected": len(selected),
    }

    # 4. No new job: send a marker item, because an n8n node with no output
    #    stops the rest of the workflow. The dedupe node drops the marker.
    if len(selected) == 0:
        return [{"json": {"__empty": True, "stats": stats}}]

    output = []
    for job in selected:
        # A copy, so the original job dict is not modified.
        item = dict(job)
        item["forras"] = "profession.hu"
        item["stats"] = stats
        output.append({"json": item})
    return output
