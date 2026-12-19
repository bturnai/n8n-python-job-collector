"""„ATS-listak keresei” node: a cégek listájából elkészíti a lista-kéréseket.

Bemenet: a config/ats_cegek.json tartalma, ahogy az „ATS cegek” Set node átadja
({"cegek": [...]}; a "data" alatti formát is elfogadja). Kimenet: kérésenként egy elem, amelyet a következő
HTTP node letölt:

    {"ceg": "Bosch", "rendszer": "smartrecruiters", "kulcs": "BoschGroup",
     "url": "https://api.smartrecruiters.com/v1/companies/BoschGroup/postings?country=hu&limit=100&offset=0",
     "method": "GET", "body": "", "meret": 100, "wdAlap": "", "wdOldal": ""}

A négy rendszer:
  greenhouse       GET, egy kérés: a cég minden állása (a magyarokat az ats_parse választja ki)
  lever            GET, egy kérés: a cég minden állása
  smartrecruiters  GET, országszűrővel (country=hu), oldalanként 100
  workday          POST, a magyar helyszínek szűrőjével (szuro), oldalanként 20

A SmartRecruiters és a Workday lapoz: PAGES oldalt kérünk le előre. Ha a válasz
szerint több állás van, mint amennyit így látunk, az ats_parse jelzi a diagnosztikának.
"""

import json

# How many pages we ask for from the systems that page. SmartRecruiters: 100 jobs
# per page (Bosch had 146 Hungarian jobs on 2026-12-14); Workday: 20 per page
# (Opella had 27).
PAGES = 3
SMARTRECRUITERS_PAGE_SIZE = 100
WORKDAY_PAGE_SIZE = 20


def company_list(items: list[dict]) -> list[dict]:
    """Kiveszi a cégek listáját a beolvasott konfigurációból.

    Parameters
    ----------
    items : list[dict]
        A node bemeneti elemei; az első a beolvasott ats_cegek.json.

    Returns
    -------
    list[dict]
        A cégek; üres lista, ha a fájl hiányzik vagy hibás.
    """
    if len(items) == 0:
        return []
    fields = items[0].get("json", {})
    content = fields.get("data")
    if not isinstance(content, dict):
        content = fields
    companies = content.get("cegek")
    if not isinstance(companies, list):
        return []
    return companies


def request(company: dict, url: str, method: str = "GET", body: str = "", page_size: int = 0) -> dict:
    """Egy lista-kérés elemként.

    Parameters
    ----------
    company : dict
        A cég a konfigurációból.
    url : str
        A letöltendő cím.
    method : str, optional
        "GET" vagy "POST".
    body : str, optional
        A POST-kérés JSON-törzse szövegként; GET-nél "".
    page_size : int, optional
        Egy oldal mérete a lapozó rendszereknél; 0, ha nincs lapozás.

    Returns
    -------
    dict
        Az n8n-elem json része.
    """
    workday_base = ""
    workday_site = ""
    if company["rendszer"] == "workday":
        host = f"https://{company['kulcs']}.{company['wd']}.myworkdayjobs.com"
        workday_base = f"{host}/wday/cxs/{company['kulcs']}/{company['oldal']}"
        workday_site = f"{host}/{company['oldal']}"
    return {
        "ceg": company["nev"],
        "rendszer": company["rendszer"],
        "kulcs": company["kulcs"],
        "url": url,
        "method": method,
        "body": body,
        "meret": page_size,
        # Workday: the API base (for the detail requests) and the public site (for the job links).
        "wdAlap": workday_base,
        "wdOldal": workday_site,
    }


def requests_for(company: dict) -> list[dict]:
    """Egy cég összes lista-kérése.

    Parameters
    ----------
    company : dict
        A cég a konfigurációból (nev, rendszer, kulcs, Workday-nél wd, oldal, szuro).

    Returns
    -------
    list[dict]
        A kérések; ismeretlen rendszernél üres lista.
    """
    system = company.get("rendszer")
    key = company.get("kulcs")
    requests = []

    if system == "greenhouse":
        url = f"https://boards-api.greenhouse.io/v1/boards/{key}/jobs"
        requests.append(request(company, url))

    elif system == "lever":
        url = f"https://api.lever.co/v0/postings/{key}?mode=json"
        requests.append(request(company, url))

    elif system == "smartrecruiters":
        for page in range(PAGES):
            offset = page * SMARTRECRUITERS_PAGE_SIZE
            url = f"https://api.smartrecruiters.com/v1/companies/{key}/postings?country=hu&limit={SMARTRECRUITERS_PAGE_SIZE}&offset={offset}"
            requests.append(request(company, url, page_size=SMARTRECRUITERS_PAGE_SIZE))

    elif system == "workday":
        for page in range(PAGES):
            offset = page * WORKDAY_PAGE_SIZE
            body = {"appliedFacets": company.get("szuro") or {}, "limit": WORKDAY_PAGE_SIZE, "offset": offset, "searchText": ""}
            base = request(company, "")
            url = base["wdAlap"] + "/jobs"
            requests.append(request(company, url, "POST", json.dumps(body), WORKDAY_PAGE_SIZE))

    return requests


def main(items: list[dict]) -> list[dict]:
    """Elkészíti az összes cég lista-kéréseit.

    Parameters
    ----------
    items : list[dict]
        A beolvasott ats_cegek.json, n8n-elemként.

    Returns
    -------
    list[dict]
        Kérésenként egy elem; ha egy módszerhez (GET, POST) nincs kérés, egy jelző helyette.
    """
    output = []
    methods_used = set()
    for company in company_list(items):
        for fields in requests_for(company):
            output.append({"json": fields})
            methods_used.add(fields["method"])

    # The next If node sends POST (Workday) and GET down separate branches. A branch
    # with no item stops in n8n, so each method gets at least a marker. Its empty url
    # makes the HTTP node fail softly, and ats_parse skips it.
    for method in ["GET", "POST"]:
        if method not in methods_used:
            output.append({"json": {"__empty": True, "url": "", "method": method, "body": ""}})
    return output
