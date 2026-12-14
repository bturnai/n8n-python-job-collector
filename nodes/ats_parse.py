"""„ATS-allasok szurese” node: a lista-válaszokból kiválogatja az új, magyar, adatos állásokat.

Bemenet: a mentett állapot (latott.json) és a lista-kérések, mindegyik a saját
HTTP-válaszával (pozíció szerint párosítva):

    {"ceg": "Bosch", "rendszer": "smartrecruiters", "kulcs": "BoschGroup", ...,
     "data": "{\"totalFound\": 146, \"content\": [...]}"}

Kimenet: állásonként egy elem. Az "url" itt még a részlet-kérés címe (azt tölti le
a következő HTTP node), a hirdetés nyilvános címe az "allasUrl"-ben van; az
ats_detail cseréli vissza. Minden elemen ott van az "atsStatusz": cégenként hány
állás jött, hány magyar, hány maradt a címszűrő után, és volt-e hiba. Ezt az
„ATS-statusz” node írja fájlba a diagnosztikának.

A címszűrő (Bálint döntései, 2026-11-16 és 12-14):
  1. ki: senior, lead, manager és a többi vezetői szó, valamint a nyelvi feltétel a címben;
  2. marad: gyakornok / intern / trainee / entry-level, ha a cím technikai;
  3. különben csak adatos vagy AI-os cím marad, és az elemzői, BI- és riportcím csak
     akkor, ha engineer, AI, ML, automation vagy Python is van benne.
"""

import json
import re

from common import dedupe_key, js_str, split_state

# Senior and leadership roles, and a language as a condition in the title.
EXCLUDED_TITLE = re.compile(
    r"\b(senior|sr|staff|lead|leader|manager|expert|head|principal|owner|director|vezető|speaker|speaking|language)\b",
    re.IGNORECASE,
)
DATA_TITLE = re.compile(
    r"(data|adat|machine learning|\bml\b|\bai\b|artificial intelligence|mesterséges intelligencia|\bllm|genai|python|databricks|\bsql\b|automation|automatiz|digitaliz|analy|analit|elemz|\bbi\b|business intelligence|report|riport)",
    re.IGNORECASE,
)
ANALYST_TITLE = re.compile(r"(analy|analit|elemz|\bbi\b|business intelligence|report|riport|controlling)", re.IGNORECASE)
ENGINEERING_TITLE = re.compile(r"(engineer|mérnök|\bai\b|\bml\b|machine learning|artificial intelligence|automation|automatiz|python|\bllm)", re.IGNORECASE)
INTERN_TITLE = re.compile(r"(\bintern\b|internship|gyakornok|trainee|entry[- ]level)", re.IGNORECASE)
# An internship stays only if it is in software, IT or data. "Engineer" alone is not
# enough: Bosch has many mechanical and electrical engineering internships.
TECHNICAL_TITLE = re.compile(r"(data|adat|\bai\b|\bml\b|machine learning|python|software|szoftver|developer|\bit\b|informatik|digital|digitális|automation|automatiz)", re.IGNORECASE)

# Greenhouse and Lever give every job of the company; these words mark the Hungarian ones.
HUNGARY_WORDS = ["hungary", "magyarország", "budapest", "debrecen", "szeged", "győr", "pécs", "miskolc", "székesfehérvár", "kecskemét"]

# The place labels the dbt staging model knows (stg_job_postings.sql).
REMOTE = "Tavmunka/Remote"
HYBRID = "Hibrid/Home office"
ANY_PLACE = "Barmilyen (helyszini is)"

# Safety limit for one run. The first run brings every open Hungarian job at once
# (about 40-70 after the title filter on 2026-12-14); after that a few a day.
MAX_NEW = 150


def is_wanted_title(title: str) -> bool:
    """Igaz, ha a cím átmegy a címszűrőn.

    Parameters
    ----------
    title : str
        Az állás címe.

    Returns
    -------
    bool
        Például "Data Engineer" → True, "Data Analyst" → False,
        "Senior Data Engineer" → False, "Software Engineering Intern" → True,
        "Villamosmérnök gyakornok" → False.
    """
    if EXCLUDED_TITLE.search(title):
        return False
    if INTERN_TITLE.search(title) and TECHNICAL_TITLE.search(title):
        return True
    if not DATA_TITLE.search(title):
        return False
    # An analyst, BI or reporting title needs an engineering or AI word too.
    if ANALYST_TITLE.search(title):
        return ENGINEERING_TITLE.search(title) is not None
    return True


def is_in_hungary(places: list[str]) -> bool:
    """Igaz, ha bármelyik helyszín Magyarországon van.

    Parameters
    ----------
    places : list[str]
        Helyszínnevek, például ["Budapest, Hungary"] vagy ["Stockholm", "Malta"].

    Returns
    -------
    bool
        Például ["Remote - Hungary"] → True, ["Wien"] → False.
    """
    for place in places:
        lower = js_str(place).lower()
        for word in HUNGARY_WORDS:
            if word in lower:
                return True
    return False


def place_label(location: str, remote: bool = False, hybrid: bool = False) -> str:
    """A munkavégzés címkéje.

    Parameters
    ----------
    location : str
        A helyszín szövege.
    remote : bool, optional
        A rendszer szerint távmunka.
    hybrid : bool, optional
        A rendszer szerint hibrid.

    Returns
    -------
    str
        REMOTE, HYBRID vagy ANY_PLACE.
    """
    lower = location.lower()
    if remote or "remote" in lower or "távmunka" in lower:
        return REMOTE
    if hybrid:
        return HYBRID
    return ANY_PLACE


def new_job(request: dict, job_id: str, title: str, location: str, label: str, job_url: str, detail_url: str) -> dict:
    """Egy állás elemként, a cég adataival.

    Parameters
    ----------
    request : dict
        A lista-kérés, amelyből az állás jött (ceg, rendszer).
    job_id : str
        Az állás azonosítója a rendszerben.
    title : str
        Az állás címe.
    location : str
        A helyszín.
    label : str
        A munkavégzés címkéje.
    job_url : str
        A hirdetés nyilvános címe.
    detail_url : str
        A részlet-kérés címe (a teljes leíráshoz).

    Returns
    -------
    dict
        Például {"id": "greenhouse:dept:123", "title": ..., "url": <részlet>, "allasUrl": <hirdetés>, ...}.
    """
    return {
        "id": f"{request['rendszer']}:{request['kulcs']}:{job_id}",
        "title": js_str(title).strip(),
        "company": request["ceg"],
        "location": location,
        "placeLabel": label,
        "url": detail_url,
        "allasUrl": job_url,
        "salaryInfo": "",
        "techs": "",
        "description": "",
        "forras": request["rendszer"],
        "rendszer": request["rendszer"],
    }


def greenhouse_jobs(request: dict, answer: dict) -> tuple[list[dict], int]:
    """A Greenhouse-válasz magyar állásai.

    Parameters
    ----------
    request : dict
        A lista-kérés.
    answer : dict
        A válasz JSON-ja ({"jobs": [...]}).

    Returns
    -------
    tuple[list[dict], int]
        A magyar állások és az összes állás száma.
    """
    all_jobs = answer.get("jobs") or []
    jobs = []
    for job in all_jobs:
        place = job.get("location") or {}
        location = place.get("name") or ""
        places = [location]
        for office in job.get("offices") or []:
            places.append(office.get("name") or "")
            places.append(office.get("location") or "")
        if not is_in_hungary(places):
            continue
        detail_url = f"https://boards-api.greenhouse.io/v1/boards/{request['kulcs']}/jobs/{job['id']}"
        label = place_label(location)
        jobs.append(new_job(request, str(job["id"]), job.get("title"), location, label, job.get("absolute_url") or "", detail_url))
    return jobs, len(all_jobs)


def lever_jobs(request: dict, answer: list) -> tuple[list[dict], int]:
    """A Lever-válasz magyar állásai.

    Parameters
    ----------
    request : dict
        A lista-kérés.
    answer : list
        A válasz JSON-ja (állások listája).

    Returns
    -------
    tuple[list[dict], int]
        A magyar állások és az összes állás száma.
    """
    jobs = []
    for job in answer:
        categories = job.get("categories") or {}
        location = categories.get("location") or ""
        other_places = categories.get("allLocations") or []
        places = [location] + other_places
        if job.get("country") != "HU" and not is_in_hungary(places):
            continue
        detail_url = f"https://api.lever.co/v0/postings/{request['kulcs']}/{job['id']}"
        workplace = job.get("workplaceType") or ""
        label = place_label(location, workplace == "remote", workplace == "hybrid")
        jobs.append(new_job(request, job["id"], job.get("text"), location, label, job.get("hostedUrl") or "", detail_url))
    return jobs, len(answer)


def smartrecruiters_jobs(request: dict, answer: dict) -> tuple[list[dict], int]:
    """A SmartRecruiters-válasz állásai (a kérés már csak a magyarokat kérte).

    Parameters
    ----------
    request : dict
        A lista-kérés.
    answer : dict
        A válasz JSON-ja ({"totalFound": 146, "content": [...]}).

    Returns
    -------
    tuple[list[dict], int]
        Az állások és a válasz szerinti összes magyar állás száma.
    """
    jobs = []
    for job in answer.get("content") or []:
        place = job.get("location") or {}
        if place.get("country") != "hu":
            continue
        location = place.get("city") or "Hungary"
        label = place_label(location, place.get("remote") is True, place.get("hybrid") is True)
        job_url = f"https://jobs.smartrecruiters.com/{request['kulcs']}/{job['id']}"
        jobs.append(new_job(request, job["id"], job.get("name"), location, label, job_url, job.get("ref") or ""))
    return jobs, answer.get("totalFound") or 0


def workday_jobs(request: dict, answer: dict) -> tuple[list[dict], int]:
    """A Workday-válasz állásai (a kérés szűrője már csak a magyarokat kérte).

    Parameters
    ----------
    request : dict
        A lista-kérés (wdAlap, wdOldal is).
    answer : dict
        A válasz JSON-ja ({"total": 27, "jobPostings": [...]}).

    Returns
    -------
    tuple[list[dict], int]
        Az állások és a válasz szerinti összes állás száma.
    """
    jobs = []
    for job in answer.get("jobPostings") or []:
        path = job.get("externalPath") or ""
        if path == "":
            continue
        # "/job/Budapest/O2C-Export-Manager_R70001317-1" -> "R70001317-1"
        last_part = path.split("/")[-1]
        job_id = last_part.split("_")[-1]
        location = job.get("locationsText") or ""
        label = place_label(location, job.get("remoteType") == "Remote", job.get("remoteType") == "Hybrid")
        jobs.append(new_job(request, job_id, job.get("title"), location, label, request["wdOldal"] + path, request["wdAlap"] + path))
    return jobs, answer.get("total") or 0


def error_text(fields: dict) -> str:
    """A HTTP node hibája szövegként, vagy "", ha nem volt hiba.

    Parameters
    ----------
    fields : dict
        Egy válasz-elem json része.

    Returns
    -------
    str
        Például "429 - Too Many Requests".
    """
    error = fields.get("error")
    if error is None:
        return ""
    if isinstance(error, dict):
        message = error.get("message") or error.get("description") or "error"
        return js_str(message)[:200]
    return js_str(error)[:200]


def read_answer(fields: dict) -> tuple[dict | list | None, str]:
    """Kiolvassa egy válasz JSON-ját.

    Parameters
    ----------
    fields : dict
        Egy válasz-elem json része (data: a válasz szövege).

    Returns
    -------
    tuple[dict | list | None, str]
        A beolvasott JSON (vagy None) és a hiba szövege (vagy "").
    """
    error = error_text(fields)
    if error != "":
        return None, error
    text = fields.get("data")
    if isinstance(text, (dict, list)):
        return text, ""
    if not text:
        return None, "empty answer"
    try:
        return json.loads(text), ""
    except ValueError:
        return None, "not JSON: " + js_str(text)[:80]


def jobs_from_answer(request: dict, answer: dict | list) -> tuple[list[dict], int]:
    """A rendszernek megfelelő olvasóval kiolvassa a válasz magyar állásait.

    Parameters
    ----------
    request : dict
        A lista-kérés.
    answer : dict | list
        A válasz JSON-ja.

    Returns
    -------
    tuple[list[dict], int]
        Az állások és az összes állás száma; ismeretlen formánál ([], 0).
    """
    system = request.get("rendszer")
    if system == "greenhouse" and isinstance(answer, dict):
        return greenhouse_jobs(request, answer)
    if system == "lever" and isinstance(answer, list):
        return lever_jobs(request, answer)
    if system == "smartrecruiters" and isinstance(answer, dict):
        return smartrecruiters_jobs(request, answer)
    if system == "workday" and isinstance(answer, dict):
        return workday_jobs(request, answer)
    return [], 0


def empty_status(request: dict) -> dict:
    """Egy cég üres statisztikája.

    Parameters
    ----------
    request : dict
        A cég egyik lista-kérése.

    Returns
    -------
    dict
        {"ceg", "rendszer", "keresek": 0, "hibak": [], "osszes": 0, "magyar": 0,
        "cimszuro_utan": 0, "uj": 0, "tobbOldalKell": False}
    """
    return {
        "ceg": request.get("ceg") or "",
        "rendszer": request.get("rendszer") or "",
        "keresek": 0,
        "hibak": [],
        # SmartRecruiters and Workday: the Hungarian total the system reports.
        "osszes": 0,
        "magyar": 0,
        "cimszuro_utan": 0,
        "uj": 0,
        "tobbOldalKell": False,
    }


def main(items: list[dict]) -> list[dict]:
    """Kiválogatja az új, magyar, adatos állásokat a lista-válaszokból.

    Parameters
    ----------
    items : list[dict]
        A mentett állapot és a lista-kérések a válaszaikkal, n8n-elemekként.

    Returns
    -------
    list[dict]
        Legfeljebb MAX_NEW új állás, mindegyiken az atsStatusz-szal; ha egy sincs,
        egyetlen „nincs új állás” jelző (szintén az atsStatusz-szal).
    """
    # 1. Separate the saved state from the answers.
    state, answers = split_state(items)
    seen_ids = set(state["seenIds"])
    seen_keys = set(state["seenKeys"])

    # 2. Read every answer. A company has one status, however many pages it has.
    status_by_company = {}
    jobs_by_id = {}
    for item in answers:
        request = item["json"]
        if request.get("__empty"):
            continue
        name = request.get("ceg") or ""
        if name not in status_by_company:
            status_by_company[name] = empty_status(request)
        status = status_by_company[name]
        status["keresek"] = status["keresek"] + 1

        answer, error = read_answer(request)
        if error != "":
            status["hibak"].append(error)
            continue

        jobs, total = jobs_from_answer(request, answer)
        # Greenhouse and Lever report every job of the company; the paging systems
        # report the same Hungarian total on every page, so keep the largest.
        if request["rendszer"] in ("greenhouse", "lever"):
            status["osszes"] = status["osszes"] + total
        elif total > status["osszes"]:
            status["osszes"] = total
        # Workday answers a page past the end with the first page again, so a
        # job is counted (and kept) only once, by its id.
        for job in jobs:
            if job["id"] not in jobs_by_id:
                jobs_by_id[job["id"]] = job
                status["magyar"] = status["magyar"] + 1

    # 3. Did the pages hold every Hungarian job? A paging system says how many it has.
    for status in status_by_company.values():
        paging = status["rendszer"] in ("smartrecruiters", "workday")
        if paging and status["osszes"] > status["magyar"]:
            status["tobbOldalKell"] = True

    # 4. Keep the wanted titles that were not seen before. Bosch posts the same job
    #    under several ids, so a company + title pair is kept once in a run too.
    new_jobs = []
    keys_in_this_run = set()
    for job in jobs_by_id.values():
        if not is_wanted_title(job["title"]):
            continue
        status = status_by_company[job["company"]]
        status["cimszuro_utan"] = status["cimszuro_utan"] + 1
        key = dedupe_key(job["company"], job["title"])
        if job["id"] in seen_ids or key in seen_keys or key in keys_in_this_run:
            continue
        keys_in_this_run.add(key)
        status["uj"] = status["uj"] + 1
        new_jobs.append(job)
    selected = new_jobs[:MAX_NEW]

    statuses = list(status_by_company.values())

    # 5. No new job: a marker, because an n8n node with no output stops its branch.
    #    Its empty url makes the detail download fail softly; ats_detail passes it on.
    if len(selected) == 0:
        return [{"json": {"__empty": True, "url": "", "atsStatusz": statuses}}]

    output = []
    for job in selected:
        item = dict(job)
        item["atsStatusz"] = statuses
        output.append({"json": item})
    return output
