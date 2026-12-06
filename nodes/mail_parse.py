"""„Ertesito levelek feldolgozasa” node: állások a mentett LinkedIn-, NoFluffJobs- és Indeed-értesítőkből.

Bemenet: a duplikátumszűrő állapota, és mentett értesítőfájlonként egy elem (az
alert_mail.py írta, az „Extract from File” node a "data" alá tette).
Kimenet: új, adatos állások ugyanabban az alakban, mint a profession.hu-állások,
legfeljebb MAX_NEW; vagy egyetlen „nincs új állás” jelző.

A fájlok a mappában maradnak, és minden este újra beolvasódnak. Ez nem gond: egy
egyszer begyűjtött állás a látottak listáján van, így legközelebb kimarad.

A három oldal másképp írja az értesítőt:
- Az Indeed sima szöveges részt küld; minden állás egy sorblokk (parse_indeed).
- A NoFluffJobs csak HTML-t küld; minden állás egy táblázatsor (parse_nofluffjobs).
- A LinkedIn szöveges részében minden állás cím, cég és helyszín, utána a
  „View job:” link (parse_linkedin).
Egyik levél sem tartalmazza a teljes hirdetésszöveget, csak egy rövid kivonatot
(Indeed) vagy semmit (NoFluffJobs, LinkedIn).
"""

import html
import re

from common import collapse_ws, dedupe_key, js_trim, split_state

# Same words as in filter_new.py. Both alerts send many non-data jobs
# (an Indeed "Data engineer" alert also lists DevOps and welding engineers).
DATA_TITLE_PATTERN = re.compile(
    r"(data|adat|analy|analit|scien|machine learning|\bml\b|\bbi\b|business intelligence|python|\bsql\b|report|riport)",
    re.IGNORECASE | re.ASCII,
)
# Safety limit, see MAX_NEW in filter_new.py.
MAX_NEW = 50

# The place labels the dbt staging model knows (stg_job_postings.sql).
# The alerts do not say hybrid or on-site, so a job is "remote" only when its
# location says so; otherwise "any" (on-site allowed), the cautious choice.
REMOTE = "Tavmunka/Remote"
ANY_PLACE = "Barmilyen (helyszini is)"


def place_label(location: str) -> str:
    """A helyszínből munkavégzési címkét készít.

    Parameters
    ----------
    location : str
        Az állás helyszíne a levélből.

    Returns
    -------
    str
        Például place_label("távmunka") → "Tavmunka/Remote",
        place_label("Budapest") → "Barmilyen (helyszini is)".
    """
    lower = location.lower()
    if "távmunka" in lower or "remote" in lower:
        return REMOTE
    return ANY_PLACE


# ---------------------------------------------------------------------------
# Indeed
# ---------------------------------------------------------------------------
# A real job block from the text part of an Indeed alert (2026-11-14):
#
#   Databricks Data Engineer
#   Nilfisk Production Kft. - Budapest 1117
#   Egyszerű jelentkezés
#   You report to the Head of Data Engineering and work closely with Finance, ...
#   1 napja
#   https://hu.indeed.com/rc/clk/dl?jk=2f46ec44e078489a&from=ja&qd=...&tk=...
#
# Line 1 title, line 2 "company - location", the last line the link, the line
# before it the age. "Egyszerű jelentkezés" (easy apply) is optional.

# The host (hu.indeed.com, sometimes cz.indeed.com) and the job key "jk".
INDEED_LINK = re.compile(r"^https://([a-z]+\.indeed\.com)/\S*[?&]jk=([0-9a-f]+)")
INDEED_AGE = re.compile(r"^(Most adták fel|\d+ napja)$")
EASY_APPLY = "Egyszerű jelentkezés"


def split_company_location(line: str) -> tuple[str, str]:
    """Szétválasztja a „cég - helyszín” sort.

    Az utolsó " - " választja el őket, mert a cégnévben is lehet ilyen.

    Parameters
    ----------
    line : str
        A sor, például "Nilfisk Production Kft. - Budapest 1117".

    Returns
    -------
    tuple[str, str]
        A cég és a helyszín, például ("Nilfisk Production Kft.", "Budapest 1117");
        ha nincs elválasztó, a teljes sor és "".
    """
    position = line.rfind(" - ")
    if position < 0:
        return line, ""
    company = line[:position]
    location = line[position + 3 :]
    return company, location


def parse_indeed(text: str) -> list[dict]:
    """Kiolvassa az állásokat egy Indeed-értesítő szöveges részéből.

    Parameters
    ----------
    text : str
        A levél szöveges része.

    Returns
    -------
    list[dict]
        Az állások, a profession.hu-állásokkal azonos mezőkkel.
    """
    jobs = []
    text = text.replace("\r\n", "\n")
    for block in text.split("\n\n"):
        # The non-empty lines of the block, without spaces at the ends.
        lines = []
        for line in block.split("\n"):
            line = js_trim(line)
            if line != "":
                lines.append(line)

        # A job block has at least: title, company - location, link.
        if len(lines) < 3:
            continue
        link = INDEED_LINK.match(lines[-1])
        # For example the header or the footer of the mail.
        if link is None:
            continue
        host = link.group(1)
        job_key = link.group(2)

        company, location = split_company_location(lines[1])

        # The lines between "company - location" and the link: the snippet,
        # and maybe the "easy apply" label and the age.
        snippet_lines = []
        for line in lines[2:-1]:
            if line == EASY_APPLY or INDEED_AGE.match(line):
                continue
            snippet_lines.append(line)

        job = {
            "id": "indeed:" + job_key,
            "title": lines[0],
            "company": company,
            "location": location,
            "placeLabel": place_label(location),
            # The link in the mail carries personal tracking codes; this one does not.
            "url": f"https://{host}/viewjob?jk={job_key}",
            "techs": "",
            "description": " ".join(snippet_lines),
            "salaryInfo": "",
            "forras": "indeed",
        }
        jobs.append(job)
    return jobs


# ---------------------------------------------------------------------------
# NoFluffJobs
# ---------------------------------------------------------------------------
# A real job row from a NoFluffJobs alert (2026-11-13), shortened:
#
#   <tr class="postings-table__item" ...>
#     <td ...><img src="...logo..."></td>
#     <td ...><div class="posting-content">
#       <a href="https://mail-link.nofluffjobs.com/click/6af6.../aHR0cHM6Ly9ub2Zs.../6af3...">
#         <h1 class="posting-content__title">Buying Specialist</h1>
#         <div class="salary-tech-container"><span class="salary-label">900 000 - 1 000 000 HUF</span></div>
#         <div><span>Tessero</span></div>
#         <div><span>in Budapest</span></div>
#       </a>
#     </div></td>
#   </tr>
#
# The link goes through NoFluffJobs' click counter. Its fifth part ("aHR0...")
# is the real address, base64-encoded (see decode_base64url).

ROW_START = '<tr class="postings-table__item"'
LINK_AND_CONTENT = re.compile(r'<a href="([^"]+)"[^>]*>(.*?)</a>', re.DOTALL)
TITLE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.DOTALL)
SALARY = re.compile(r'class="salary-label"[^>]*>(.*?)</span>', re.DOTALL)
TAG = re.compile(r"<[^>]+>")

# The 64 letters of "base64url", in order: letter number 0 is "A", 63 is "_".
BASE64URL_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def decode_base64url(code: str) -> str:
    """Visszafejt egy base64url-kódolt szöveget.

    Parameters
    ----------
    code : str
        A kódolt szöveg.

    Returns
    -------
    str
        A visszafejtett szöveg, például
        decode_base64url("aHR0cHM6Ly9ub2ZsdWZmam9icy5jb20vaHU") → "https://nofluffjobs.com/hu";
        "", ha valamelyik betű nem base64url.
    """
    # The sandbox does not allow the base64 module, so it is done by hand:
    # every letter stands for a number 0-63, that is 6 bits. Written one after
    # the other, every 8 bits make one byte of the text. Leftover bits at the
    # end (fewer than 8) are padding.
    bits = ""
    for letter in code.rstrip("="):
        number = BASE64URL_LETTERS.find(letter)
        if number < 0:
            return ""
        # 06b: binary, 6 digits, 0-padded.
        bits += f"{number:06b}"

    data = bytearray()
    for start in range(0, len(bits) - 7, 8):
        eight_bits = bits[start : start + 8]
        # 8 binary digits -> 0..255
        data.append(int(eight_bits, 2))
    return data.decode("utf-8", "replace")


def nofluffjobs_address(click_link: str) -> str:
    """Kiveszi a hirdetés saját címét a követőkódos linkből.

    Parameters
    ----------
    click_link : str
        A levélben lévő link, például
        "https://mail-link.nofluffjobs.com/click/6af6/aHR0cHM6Ly9ub2ZsdWZmam9icy5jb20vaHUvam9iL2J1eWluZy1zcGVjaWFsaXN0LXRlc3Nlcm8tYnVkYXBlc3Q_Y3JpdGVyaWE9/6af3".

    Returns
    -------
    str
        A hirdetés címe, például
        "https://nofluffjobs.com/hu/job/buying-specialist-tessero-budapest";
        "", ha a link nem állásra mutat.
    """
    parts = click_link.split("/")
    # ["https:", "", "mail-link.nofluffjobs.com", "click", "6af6", "aHR0...", "6af3"]
    if len(parts) < 6 or parts[3] != "click":
        return ""
    address = decode_base64url(parts[5])
    # Drop "?criteria=&utm_source=email..."
    address = address.split("?")[0]
    if not address.startswith("https://nofluffjobs.com/"):
        return ""
    if "/job/" not in address:
        return ""
    return address


def clean_text(fragment: str) -> str:
    """Egy HTML-darabból sima szöveget készít: címkék nélkül, visszafejtett entitásokkal, rendezett szóközökkel.

    Parameters
    ----------
    fragment : str
        A HTML-darab.

    Returns
    -------
    str
        Például clean_text(" <b>R&amp;D</b>  Analyst ") → "R&D Analyst".
    """
    text = TAG.sub(" ", fragment)
    text = html.unescape(text)
    return js_trim(collapse_ws(text))


def text_pieces(fragment: str) -> list[str]:
    """Egy HTML-darab különálló szövegei, sorrendben.

    Parameters
    ----------
    fragment : str
        A HTML-darab.

    Returns
    -------
    list[str]
        Például text_pieces("<h1>Buying Specialist</h1><span>Tessero</span><span>in Budapest</span>")
        → ["Buying Specialist", "Tessero", "in Budapest"].
    """
    pieces = []
    for piece in TAG.split(fragment):
        piece = clean_text(piece)
        if piece != "":
            pieces.append(piece)
    return pieces


def parse_nofluffjobs(page: str) -> list[dict]:
    """Kiolvassa az állásokat egy NoFluffJobs-értesítő HTML-jéből.

    Parameters
    ----------
    page : str
        A levél HTML-je.

    Returns
    -------
    list[dict]
        Az állások, a profession.hu-állásokkal azonos mezőkkel.
    """
    jobs = []
    rows = page.split(ROW_START)
    # rows[0] is the part of the mail before the first job.
    for row in rows[1:]:
        link = LINK_AND_CONTENT.search(row)
        if link is None:
            continue
        url = nofluffjobs_address(link.group(1))
        if url == "":
            continue
        content = link.group(2)

        title_match = TITLE.search(content)
        if title_match is None:
            continue
        title = clean_text(title_match.group(1))

        # Only a real amount counts as salary; "Fizetés az első interjún"
        # (salary at the first interview) or "Check Salary Match" do not.
        salary = ""
        salary_match = SALARY.search(content)
        if salary_match is not None:
            salary_text = clean_text(salary_match.group(1))
            if re.search(r"\d", salary_text):
                salary = salary_text

        # The last two texts of the link are the company and "in <place>".
        pieces = text_pieces(content)
        if len(pieces) < 3:
            continue
        company = pieces[-2]
        location = pieces[-1]
        location = location.removeprefix("in ")

        job_slug = url.split("/job/")[1]
        job = {
            "id": "nofluffjobs:" + job_slug,
            "title": title,
            "company": company,
            "location": location,
            "placeLabel": place_label(location),
            "url": url,
            "techs": "",
            "description": "",
            "salaryInfo": salary,
            "forras": "nofluffjobs",
        }
        jobs.append(job)
    return jobs


# ---------------------------------------------------------------------------
# LinkedIn
# ---------------------------------------------------------------------------
# A real job from the text part of a LinkedIn job alert (2026-12-05), the link shortened:
#
#   Data Engineer gyakornok
#   Bosch Hungary
#   Budapest
#
#   3 connections
#   View job: https://www.linkedin.com/comm/jobs/view/4497316426/?trackingId=...
#
#   ---------------------------------------------------------
#
# Title, company and location are the three lines before the link. Between them
# and the link there may be extra lines ("3 connections", "This company is actively
# hiring"), and before the first job the greeting of the mail. So the parser starts
# at every "View job:" line and walks upwards: it skips the extra lines and keeps
# the first three other lines, but never goes past the dashed line before the job.

LINKEDIN_VIEW = re.compile(r"^View job: https://www\.linkedin\.com/comm/jobs/view/(\d+)/")
# The extra lines seen in 299 alerts (2026-08-30 - 12-06).
LINKEDIN_EXTRA = re.compile(r"^(This company is actively hiring|Apply with resume & profile|\d+ connections?|\d+ (school|company) alumni)$")
# The dashed line between two jobs.
SEPARATOR = re.compile(r"^-{20,}$")


def linkedin_header(lines: list[str], view_line: int) -> list[str]:
    """Megkeresi egy LinkedIn-állás cím, cég és helyszín sorát a „View job:” sor fölött.

    Parameters
    ----------
    lines : list[str]
        A levél sorai, a végükön lévő szóközök nélkül.
    view_line : int
        A „View job:” sor sorszáma.

    Returns
    -------
    list[str]
        [cím, cég, helyszín]; ha nincs meg mind a három, kevesebb elem.
    """
    header = []
    k = view_line - 1
    while k >= 0 and len(header) < 3:
        line = lines[k]
        if SEPARATOR.match(line):
            break
        if line != "" and not LINKEDIN_EXTRA.match(line):
            # Walking upwards, so each line goes in front of the ones found before.
            header.insert(0, line)
        k = k - 1
    return header


def parse_linkedin(text: str) -> list[dict]:
    """Kiolvassa az állásokat egy LinkedIn-értesítő szöveges részéből.

    Parameters
    ----------
    text : str
        A levél szöveges része.

    Returns
    -------
    list[dict]
        Az állások, a profession.hu-állásokkal azonos mezőkkel.
    """
    text = text.replace("\r\n", "\n")
    lines = []
    for line in text.split("\n"):
        lines.append(js_trim(line))

    jobs = []
    for i, line in enumerate(lines):
        link = LINKEDIN_VIEW.match(line)
        if link is None:
            continue
        job_id = link.group(1)
        header = linkedin_header(lines, i)
        if len(header) < 3:
            continue
        title = header[0]
        company = header[1]
        location = header[2]

        job = {
            "id": "linkedin:" + job_id,
            "title": title,
            "company": company,
            "location": location,
            "placeLabel": place_label(location),
            # The link in the mail carries personal tracking codes; this one does not.
            "url": f"https://www.linkedin.com/jobs/view/{job_id}/",
            "techs": "",
            "description": "",
            "salaryInfo": "",
            "forras": "linkedin",
        }
        jobs.append(job)
    return jobs


# ---------------------------------------------------------------------------
# The node
# ---------------------------------------------------------------------------


def parse_mail(mail: dict) -> list[dict]:
    """A mentett levelet az oldalának megfelelő feldolgozóhoz küldi.

    Parameters
    ----------
    mail : dict
        Egy mentett értesítő (az alert_mail.py fájlja).

    Returns
    -------
    list[dict]
        A levél állásai; ismeretlen levélnél üres lista.
    """
    if mail.get("forras") == "indeed":
        text = mail.get("szoveg") or ""
        return parse_indeed(text)
    if mail.get("forras") == "nofluffjobs":
        page = mail.get("html") or ""
        return parse_nofluffjobs(page)
    if mail.get("forras") == "linkedin":
        text = mail.get("szoveg") or ""
        return parse_linkedin(text)
    return []


def is_new_data_job(job: dict, seen_ids: set[str], seen_keys: set[str]) -> bool:
    """Megmondja, hogy új-e az állás, és adatos-e a címe.

    Parameters
    ----------
    job : dict
        Az állás.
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
    """Kiolvassa az értesítőkből az új, adatos állásokat.

    Parameters
    ----------
    items : list[dict]
        A mentett állapot és az értesítőfájlok, n8n-elemekként.

    Returns
    -------
    list[dict]
        Legfeljebb MAX_NEW új állás; ha egy sincs, egyetlen „nincs új állás” jelző.
    """
    # 1. Separate the saved state from the mail files.
    state, mail_items = split_state(items)
    seen_ids = set(state["seenIds"])
    seen_keys = set(state["seenKeys"])

    # 2. Every mail -> jobs. An item without a saved mail under "data" is skipped:
    #    when the folder is empty, the file nodes pass on an empty or error item.
    jobs = []
    for item in mail_items:
        mail = item["json"].get("data")
        if not isinstance(mail, dict):
            continue
        mail_jobs = parse_mail(mail)
        jobs.extend(mail_jobs)

    # 3. The same job comes in several mails (Indeed repeats them for days): keep one.
    jobs_by_id = {}
    for job in jobs:
        if job["id"] not in jobs_by_id:
            jobs_by_id[job["id"]] = job

    # 4. Keep the new, data-related jobs, at most MAX_NEW of them.
    new_jobs = []
    for job in jobs_by_id.values():
        if is_new_data_job(job, seen_ids, seen_keys):
            new_jobs.append({"json": job})

    # An n8n node with no output stops its branch, so send a marker instead.
    if len(new_jobs) == 0:
        return [{"json": {"__empty": True}}]
    return new_jobs[:MAX_NEW]
