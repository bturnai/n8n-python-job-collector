"""„Hirdetes-szoveg kinyerese” node: sima szöveg egy profession.hu-állásoldalból.

Bemenet: kiválasztott állásonként egy elem – az álláskártya mezői a letöltött
részletes oldallal (`data`) együtt. Kimenet: az álláskártya, kiegészítve ezekkel:
- `description`: a hirdetés szövege a címkéivel, addig, ahol a hirdetés véget ér;
- `requirements`, `tasks`, `nice_to_have`, `offer`: a hirdetés szakaszai, listaként;
- `tags`: a profession.hu saját elvárás-címkéi (nyelv, tapasztalat, végzettség);
- `techs`: a profession.hu technológia-címkéi, például "PYTHON, SQL, GIT".
"""

import html
import re

HTTP_FIELDS = ["data", "body", "error"]
DESCRIPTION_LIMIT = 10000

DESCRIPTION_HEADINGS = ["Allas leirasa", "Állás leírása"]

# The sections of the posting. The visible heading is free text that the company
# writes ("Requirements", "Elvárások", "What You Will Bring:", ... 16 kinds in 124
# postings), but the HTML under it carries a fixed marker, the same on every page:
#     <div id="requirements" itemprop="requirements"> ... </div>
# So the sections are found by this marker, not by the heading.
# Output field: itemprop on the page.
SECTIONS = {
    "requirements": "requirements",
    "tasks": "tasks",
    "nice_to_have": "other",
    "offer": "offer",
}

# A section ends where the next one starts, or where the tag lists below the
# posting start (whichever comes first).
SECTION_END_MARKERS = ['<div id="box_', '<li class="sr-only">', "</section>", "<script"]

# Tags that end a line when the HTML is turned into lines: list items, line breaks,
# paragraphs, headings and blocks.
LINE_BREAK_TAG = re.compile(r"</?(li|br|p|h[1-6]|div|tr)\b[^>]*>", re.IGNORECASE)
ANY_TAG = re.compile(r"<[^>]+>")
# Bullet characters some companies type at the start of a line: "• SQL", "- SQL".
BULLET_AT_START = re.compile(r"^[•·▪◦‣●○■□➢►\-*–]+\s*")

# Where the posting ends on the page. Before these come the posting and its tags
# ("Teljes munkaidő", "Angol középfok", "Nem kell tapasztalat"); after them the
# company profile, its ratings, similar jobs and the site footer.
DESCRIPTION_END_MARKERS = ["Egyéb adatok és információk", "Egyeb adatok es informaciok", "Hasonló állások", "Hasonlo allasok"]


def strip_html(page: str) -> str:
    """Egy HTML-oldalt egyetlen sor sima szöveggé alakít.

    Parameters
    ----------
    page : str
        Az oldal HTML-je.

    Returns
    -------
    str
        Például "<p>SQL&amp;Python</p>\\n<p>Remote</p>" → "SQL&Python Remote".
    """
    text = page

    # Drop <script> and <style> blocks with their content: they are code, not text.
    # [\s\S]*? means "any characters, as few as possible", so the match stops at
    # the first closing tag.
    text = re.sub(r"<script[\s\S]*?</script>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.IGNORECASE)

    # Replace every remaining tag (<p>, </div>, <a href="...">) with a space.
    text = re.sub(r"<[^>]+>", " ", text)

    # Turn the common HTML entities back into characters.
    text = text.replace("&nbsp;", " ")
    text = text.replace("&amp;", "&")
    text = text.replace("&quot;", '"')
    text = text.replace("&#039;", "'")
    text = text.replace("&#39;", "'")
    text = text.replace("&lt;", "<")
    text = text.replace("&gt;", ">")

    # Collapse every run of whitespace into a single space, then trim the ends.
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def find_first_heading(text: str, headings: list[str]) -> int:
    """Megkeresi az első előforduló címsort a szövegben.

    Parameters
    ----------
    text : str
        A szöveg.
    headings : list[str]
        A keresett címsorok, sorrendben.

    Returns
    -------
    int
        Az elsőként megtalált címsor pozíciója, vagy -1, ha egyik sincs benne.
    """
    for heading in headings:
        position = text.find(heading)
        if position >= 0:
            return position
    return -1


def find_end(text: str, markers: list[str]) -> int:
    """Megkeresi a szövegben legkorábban előforduló végjelzőt.

    Parameters
    ----------
    text : str
        A szöveg.
    markers : list[str]
        A végjelzők.

    Returns
    -------
    int
        A legkorábbi végjelző pozíciója, vagy -1, ha egyik sincs benne. Például a
        "hirdetés ... Hasonló állások ... Egyéb adatok és információk" szövegben a
        „Hasonló állások” pozíciója, mert az van előbb.
    """
    earliest = -1
    for marker in markers:
        position = text.find(marker)
        if position < 0:
            continue
        if earliest < 0 or position < earliest:
            earliest = position
    return earliest


def html_to_lines(part: str) -> list[str]:
    """Egy HTML-darabot tiszta sorok listájává alakít, listaelemenként vagy soronként egyet.

    A cégek háromféleképpen írnak egy szakaszt, mindhármat kezeli:
    "<ul><li>SQL</li><li>Python</li></ul>" → ["SQL", "Python"]
    "• SQL<br/>• Python"                   → ["SQL", "Python"]
    "<p>We need SQL.</p>"                   → ["We need SQL."]

    Parameters
    ----------
    part : str
        A HTML-darab.

    Returns
    -------
    list[str]
        A nem üres sorok, a sor eleji felsorolásjelek nélkül.
    """
    text = LINE_BREAK_TAG.sub("\n", part)
    text = ANY_TAG.sub(" ", text)
    # "&amp;" -> "&", "&#039;" -> "'"
    text = html.unescape(text)
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"\s+", " ", line)
        line = line.strip()
        line = BULLET_AT_START.sub("", line)
        if line != "":
            lines.append(line)
    return lines


def read_section(page: str, itemprop: str) -> list[str]:
    """Kiolvassa egy szakasz sorait az itemprop-jelzője alapján.

    Parameters
    ----------
    page : str
        Az oldal HTML-je.
    itemprop : str
        A szakasz jelzője, például "requirements".

    Returns
    -------
    list[str]
        A szakasz sorai, például ["Magabiztos Python-tudás", "Erős SQL", ...];
        üres lista, ha nincs ilyen szakasz.
    """
    match = re.search(r'itemprop="' + itemprop + r'"[^>]*>', page)
    if match is None:
        return []
    rest = page[match.end() :]
    end = len(rest)
    for marker in SECTION_END_MARKERS:
        position = rest.find(marker)
        if position >= 0 and position < end:
            end = position
    return html_to_lines(rest[:end])


def read_tech_tags(page: str) -> str:
    """Kiolvassa a profession.hu technológia-címkéit egyetlen szövegként.

    Az oldalon: <div class="my-auto techStacks"><span class="bullet-wrapper">PYTHON</span>...</div>

    Parameters
    ----------
    page : str
        Az oldal HTML-je.

    Returns
    -------
    str
        Például "PYTHON, SQL, GIT"; "", ha az oldalon nincs ilyen címke.
    """
    match = re.search(r'class="my-auto techStacks">(.*?)</div>', page, re.DOTALL)
    if match is None:
        return ""
    tags = []
    raw_tags = re.findall(r'class="bullet-wrapper">(.*?)</span>', match.group(1), re.DOTALL)
    for tag in raw_tags:
        tag = html.unescape(tag)
        tag = tag.strip()
        if tag != "":
            tags.append(tag)
    return ", ".join(tags)


def read_requirement_tags(page: str) -> list[str]:
    """Kiolvassa a profession.hu elvárás-címkéit: nyelv, tapasztalat, végzettség.

    Az oldalon: <li class="sr-only"><h3> Elvárások </h3><ul><li> Angol középfok </li>...

    Parameters
    ----------
    page : str
        Az oldal HTML-je.

    Returns
    -------
    list[str]
        Például ["Angol középfok", "3-5 év tapasztalat", "Főiskola"]; üres lista, ha nincs.
    """
    match = re.search(r"<h3>\s*Elvárások\s*</h3>\s*<ul>(.*?)</ul>", page, re.DOTALL)
    if match is None:
        return []
    return html_to_lines(match.group(1))


def get_page_html(fields: dict) -> str:
    """Visszaadja a letöltött oldal HTML-jét.

    Parameters
    ----------
    fields : dict
        Egy elem json része; a HTML a `data` alatt van, néhány HTTP-node-verziónál a `body` alatt.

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


def main(items: list[dict]) -> list[dict]:
    """Minden letöltött állásoldalból kinyeri a leírást, a szakaszokat és a címkéket.

    Parameters
    ----------
    items : list[dict]
        Kiválasztott állásonként egy elem: az álláskártya és a letöltött oldal.

    Returns
    -------
    list[dict]
        Állásonként egy elem: a kártya mezői a HTTP-mezők nélkül, kiegészítve a
        description, requirements, tasks, nice_to_have, offer, tags és techs mezőkkel.
    """
    jobs = []
    for item in items:
        fields = item["json"]

        job = {}
        for key, value in fields.items():
            if key not in HTTP_FIELDS:
                job[key] = value

        # 2. The page as plain text.
        page = get_page_html(fields)
        text = strip_html(page)

        # 3. The description: from its heading if found, otherwise the whole text,
        #    up to where the posting ends on the page (then the safety limit).
        description = text
        start = find_first_heading(text, DESCRIPTION_HEADINGS)
        if start >= 0:
            description = text[start:]
        end = find_end(description, DESCRIPTION_END_MARKERS)
        if end > 0:
            description = description[:end]
            description = description.strip()
        description = description[:DESCRIPTION_LIMIT]
        if description == "":
            # "Could not extract."
            description = "(nem sikerult kinyerni)"

        # 4. The sections and the tags, read from the HTML, not from the text.
        job["techs"] = read_tech_tags(page)
        job["description"] = description
        for field, itemprop in SECTIONS.items():
            job[field] = read_section(page, itemprop)
        job["tags"] = read_requirement_tags(page)
        jobs.append({"json": job})
    return jobs
