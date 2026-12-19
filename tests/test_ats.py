"""Az ATS-gyűjtő tesztjei (ats_urls.py, ats_parse.py, ats_detail.py, ats_status.py).

A minták a valódi válaszok formáját követik (2026-12-14), rövidítve; hálózat nem kell.
"""

import json
import pathlib
import sys
from datetime import datetime

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "nodes"))
sys.path.insert(0, str(ROOT / "scripts"))

import ats_aliases
import ats_detail
import ats_parse
import ats_status
import ats_urls
import workflow_collector

STATE = {"json": {"data": {"seenIds": [], "seenKeys": []}}}

GREENHOUSE = {"nev": "DEPT", "rendszer": "greenhouse", "kulcs": "dept"}
LEVER = {"nev": "Qualysoft", "rendszer": "lever", "kulcs": "qualysoft"}
SMARTRECRUITERS = {"nev": "Bosch", "rendszer": "smartrecruiters", "kulcs": "BoschGroup"}
WORKDAY = {
    "nev": "Opella",
    "rendszer": "workday",
    "kulcs": "opella",
    "wd": "wd103",
    "oldal": "OpellaCareers",
    "szuro": {"locationCountry": ["9db257f5937e4421b2fac64eec6832f8"]},
}


def answer(company: dict, data: object, page: int = 0) -> dict:
    """Egy lista-kérés a válaszával, ahogy a merge node után az ats_parse kapja.

    Parameters
    ----------
    company : dict
        A cég a konfigurációból.
    data : object
        A válasz JSON-ja (szöveggé alakítva kerül az elembe).
    page : int, optional
        Hányadik kérése a cégnek (a lapozó rendszereknél).

    Returns
    -------
    dict
        Az n8n-elem.
    """
    requests = ats_urls.requests_for(company)
    fields = dict(requests[page])
    fields["data"] = json.dumps(data)
    return {"json": fields}


def jobs_of(output: list[dict]) -> list[dict]:
    """Az ats_parse kimenetének állásai, a jelző nélkül.

    Parameters
    ----------
    output : list[dict]
        Az ats_parse kimenete.

    Returns
    -------
    list[dict]
        Az állások json része.
    """
    jobs = []
    for item in output:
        if not item["json"].get("__empty"):
            jobs.append(item["json"])
    return jobs


def status_of(output: list[dict], company: str) -> dict:
    """Egy cég sora az atsStatusz-ban.

    Parameters
    ----------
    output : list[dict]
        Az ats_parse kimenete.
    company : str
        A cég neve.

    Returns
    -------
    dict
        A cég statisztikája.
    """
    for status in output[0]["json"]["atsStatusz"]:
        if status["ceg"] == company:
            return status
    raise AssertionError(company)


# --- Title filter ------------------------------------------------------------


def test_title_filter_keeps_data_and_ai_roles() -> None:
    """Az adatos és AI-os címek maradnak."""
    for title in ["Data Engineer", "AI Engineer – Agentic AI", "Data Engineer Trainee", "Microsoft Fabric Data Engineer", "Junior Data Scientist", "Data Analytics Engineer"]:
        assert ats_parse.is_wanted_title(title), title


def test_title_filter_drops_senior_and_language_roles() -> None:
    """A vezetői és nyelvi feltételes címek kiesnek."""
    for title in ["Senior Data Engineer", "Data Pipeline Migration Team Lead", "Machine Learning Team Leader", "AI Consultant (German Speaking)", "Head of Data"]:
        assert not ats_parse.is_wanted_title(title), title


def test_title_filter_drops_analyst_titles_without_engineering() -> None:
    """Az elemzői, BI- és riportcím csak engineer/AI/ML/automation/Python szóval marad (2026-12-14)."""
    assert not ats_parse.is_wanted_title("Data Analyst")
    assert not ats_parse.is_wanted_title("Reporting & Analytics Professional")
    assert not ats_parse.is_wanted_title("Security Analyst")
    assert ats_parse.is_wanted_title("Internal Reporting & AI Operations Coordinator")
    assert ats_parse.is_wanted_title("Analytics Engineer")


def test_title_filter_keeps_only_technical_internships() -> None:
    """A gyakornoki hely csak szoftveres, IT-s vagy adatos címmel marad."""
    assert ats_parse.is_wanted_title("Szoftverfejlesztő gyakornok")
    assert ats_parse.is_wanted_title("IT infrastruktúra gyakornok")
    assert ats_parse.is_wanted_title("Digital Trainee")
    assert not ats_parse.is_wanted_title("Villamosmérnök gyakornok")
    assert not ats_parse.is_wanted_title("Beszállítás fejlesztő gyakornok")


# --- List requests -------------------------------------------------------------


def test_list_requests_for_every_system() -> None:
    """A négy rendszer a saját lista-kérését kapja; a lapozók PAGES oldalt."""
    config = {"json": {"data": {"cegek": [GREENHOUSE, LEVER, SMARTRECRUITERS, WORKDAY]}}}
    output = ats_urls.main([config])
    urls = []
    for item in output:
        urls.append(item["json"]["url"])
    assert urls[0] == "https://boards-api.greenhouse.io/v1/boards/dept/jobs"
    assert urls[1] == "https://api.lever.co/v0/postings/qualysoft?mode=json"
    assert urls[2] == "https://api.smartrecruiters.com/v1/companies/BoschGroup/postings?country=hu&limit=100&offset=0"
    assert urls[3].endswith("offset=100")
    assert len(output) == 2 + 2 * ats_urls.PAGES


def test_workday_request_is_a_post_with_the_hungary_filter() -> None:
    """A Workday POST-ot kap, a magyar szűrővel és az oldal eltolásával."""
    requests = ats_urls.requests_for(WORKDAY)
    second = requests[1]
    assert second["method"] == "POST"
    assert second["url"] == "https://opella.wd103.myworkdayjobs.com/wday/cxs/opella/OpellaCareers/jobs"
    body = json.loads(second["body"])
    assert body["appliedFacets"] == WORKDAY["szuro"]
    assert body["offset"] == 20
    assert second["wdOldal"] == "https://opella.wd103.myworkdayjobs.com/OpellaCareers"


def test_no_company_gives_a_marker() -> None:
    """Hiányzó vagy üres konfignál mindkét ágra egy-egy jelző megy, nem üres kimenet."""
    output = ats_urls.main([{"json": {}}])
    assert len(output) == 2
    assert output[0]["json"]["__empty"] is True
    assert output[1]["json"]["__empty"] is True


# --- Parsing the lists -----------------------------------------------------------


def test_greenhouse_keeps_the_hungarian_jobs() -> None:
    """A Greenhouse minden állást ad; csak a magyar helyszínűek maradnak."""
    data = {"jobs": [
        {"id": 1, "title": "Data Engineer", "location": {"name": "Budapest, Zagreb"}, "absolute_url": "https://job-boards.greenhouse.io/dept/jobs/1"},
        {"id": 2, "title": "Data Engineer", "location": {"name": "Berlin"}, "absolute_url": "x"},
        {"id": 3, "title": "AI Engineer", "location": {"name": "Remote"}, "offices": [{"name": "Hungary", "location": None}], "absolute_url": "y"},
    ]}
    jobs = jobs_of(ats_parse.main([STATE, answer(GREENHOUSE, data)]))
    ids = []
    for job in jobs:
        ids.append(job["id"])
    assert ids == ["greenhouse:dept:1", "greenhouse:dept:3"]
    assert jobs[0]["url"] == "https://boards-api.greenhouse.io/v1/boards/dept/jobs/1"
    assert jobs[0]["allasUrl"] == "https://job-boards.greenhouse.io/dept/jobs/1"
    assert jobs[0]["forras"] == "greenhouse"
    assert jobs[1]["placeLabel"] == ats_parse.REMOTE


def test_lever_uses_the_country_and_the_workplace_type() -> None:
    """A Lever-állás a country mező vagy a helyszín alapján magyar; hibrid címkét kap."""
    data = [
        {"id": "a-1", "text": "Data Engineer", "country": "HU", "workplaceType": "hybrid", "categories": {"location": "Budapest"}, "hostedUrl": "https://jobs.lever.co/qualysoft/a-1"},
        {"id": "a-2", "text": "Data Engineer", "country": "AT", "categories": {"location": "Wien", "allLocations": ["Wien"]}, "hostedUrl": "x"},
    ]
    jobs = jobs_of(ats_parse.main([STATE, answer(LEVER, data)]))
    assert len(jobs) == 1
    assert jobs[0]["placeLabel"] == ats_parse.HYBRID
    assert jobs[0]["url"] == "https://api.lever.co/v0/postings/qualysoft/a-1"


def test_smartrecruiters_job_and_missing_pages() -> None:
    """A SmartRecruiters-állás linkje a nyilvános oldal; ha több magyar állás van, mint amennyit láttunk, jelez."""
    data = {"totalFound": 146, "content": [
        {"id": "744", "name": "AI Engineer", "ref": "https://api.smartrecruiters.com/v1/companies/BoschGroup/postings/744",
         "location": {"city": "Budapest", "country": "hu", "remote": False, "hybrid": True}},
    ]}
    output = ats_parse.main([STATE, answer(SMARTRECRUITERS, data)])
    job = jobs_of(output)[0]
    assert job["allasUrl"] == "https://jobs.smartrecruiters.com/BoschGroup/744"
    assert job["url"].endswith("/postings/744")
    status = status_of(output, "Bosch")
    assert status["osszes"] == 146
    assert status["tobbOldalKell"] is True


def test_workday_page_past_the_end_is_counted_once() -> None:
    """A Workday a túl nagy eltolásra az első oldalt adja újra: egy állás egyszer számít."""
    data = {"total": 1, "jobPostings": [{"title": "Data Engineer", "externalPath": "/job/Budapest/Data-Engineer_R700-1", "locationsText": "Budapest"}]}
    output = ats_parse.main([STATE, answer(WORKDAY, data, 0), answer(WORKDAY, data, 1)])
    jobs = jobs_of(output)
    assert len(jobs) == 1
    assert jobs[0]["id"] == "workday:opella:R700-1"
    assert jobs[0]["allasUrl"] == "https://opella.wd103.myworkdayjobs.com/OpellaCareers/job/Budapest/Data-Engineer_R700-1"
    status = status_of(output, "Opella")
    assert status["magyar"] == 1
    assert status["keresek"] == 2
    assert status["tobbOldalKell"] is False


def test_seen_jobs_and_repeats_in_the_run_are_skipped() -> None:
    """A látott azonosító és cég–cím kimarad, és egy futáson belül is egyszer jön ugyanaz a cím."""
    data = {"jobs": [
        {"id": 1, "title": "Data Engineer", "location": {"name": "Budapest"}, "absolute_url": "a"},
        {"id": 2, "title": "Data Engineer", "location": {"name": "Budapest"}, "absolute_url": "b"},
        {"id": 3, "title": "AI Engineer", "location": {"name": "Budapest"}, "absolute_url": "c"},
        {"id": 4, "title": "Python Developer", "location": {"name": "Budapest"}, "absolute_url": "d"},
    ]}
    state = {"json": {"data": {"seenIds": ["greenhouse:dept:3"], "seenKeys": ["dept|python developer"]}}}
    output = ats_parse.main([state, answer(GREENHOUSE, data)])
    ids = []
    for job in jobs_of(output):
        ids.append(job["id"])
    assert ids == ["greenhouse:dept:1"]
    status = status_of(output, "DEPT")
    assert status["cimszuro_utan"] == 4
    assert status["uj"] == 1


def test_error_answer_goes_to_the_status_and_gives_a_marker() -> None:
    """Hibás válasznál nincs állás, a hiba a státuszba kerül, és jelző megy tovább."""
    fields = dict(ats_urls.requests_for(WORKDAY)[0])
    fields["error"] = {"message": "429 - Too Many Requests"}
    output = ats_parse.main([STATE, {"json": fields}])
    assert output[0]["json"]["__empty"] is True
    assert output[0]["json"]["url"] == ""
    assert status_of(output, "Opella")["hibak"] == ["429 - Too Many Requests"]


# --- Descriptions ------------------------------------------------------------------


def detail_item(job: dict, data: object) -> dict:
    """Egy állás a részlet-válaszával, ahogy az ats_detail kapja.

    Parameters
    ----------
    job : dict
        Az ats_parse egy állása.
    data : object
        A részlet-válasz JSON-ja.

    Returns
    -------
    dict
        Az n8n-elem.
    """
    fields = dict(job)
    fields["data"] = json.dumps(data)
    return {"json": fields}


def parsed_job(company: dict, data: object) -> dict:
    """Az ats_parse első állása egy lista-válaszból.

    Parameters
    ----------
    company : dict
        A cég.
    data : object
        A lista-válasz.

    Returns
    -------
    dict
        Az állás.
    """
    return jobs_of(ats_parse.main([STATE, answer(company, data)]))[0]


def test_greenhouse_description_is_decoded_twice() -> None:
    """A Greenhouse-leírás kétszer kódolt HTML; sima szöveg lesz belőle, a link a nyilvános cím."""
    job = parsed_job(GREENHOUSE, {"jobs": [{"id": 1, "title": "Data Engineer", "location": {"name": "Budapest"}, "absolute_url": "https://job-boards.greenhouse.io/dept/jobs/1"}]})
    content = "&lt;p&gt;You build pipelines.&lt;/p&gt;&lt;ul&gt;&lt;li&gt;SQL &amp;amp; dbt&lt;/li&gt;&lt;/ul&gt;"
    output = ats_detail.main([detail_item(job, {"content": content})])
    result = output[0]["json"]
    assert result["description"] == "You build pipelines.\nSQL & dbt"
    assert result["url"] == "https://job-boards.greenhouse.io/dept/jobs/1"
    assert "allasUrl" not in result
    assert "atsStatusz" not in result


def test_lever_description_has_the_lists() -> None:
    """A Lever-leírás: bevezető, a listák a címükkel, a záró rész."""
    job = parsed_job(LEVER, [{"id": "a-1", "text": "Data Engineer", "country": "HU", "categories": {"location": "Budapest"}, "hostedUrl": "h"}])
    data = {"descriptionPlain": "Intro.", "lists": [{"text": "Requirements", "content": "<li>Python</li><li>SQL</li>"}], "additionalPlain": "Benefits."}
    result = ats_detail.main([detail_item(job, data)])[0]["json"]
    assert result["description"] == "Intro.\nRequirements\nPython\nSQL\nBenefits."


def test_smartrecruiters_description_skips_the_company_part() -> None:
    """A SmartRecruiters-leírásból a cégbemutató kimarad."""
    job = parsed_job(SMARTRECRUITERS, {"totalFound": 1, "content": [{"id": "1", "name": "Data Engineer", "ref": "r", "location": {"city": "Budapest", "country": "hu"}}]})
    sections = {
        "companyDescription": {"text": "<p>About Bosch</p>"},
        "jobDescription": {"text": "<p>Build data products.</p>"},
        "qualifications": {"text": "<ul><li>PySpark</li></ul>"},
    }
    result = ats_detail.main([detail_item(job, {"jobAd": {"sections": sections}})])[0]["json"]
    assert result["description"] == "Build data products.\nPySpark"


def test_workday_detail_fills_a_missing_location() -> None:
    """Ha a Workday-lista nem adott helyszínt, a részletből jön."""
    job = parsed_job(WORKDAY, {"total": 1, "jobPostings": [{"title": "Data Engineer", "externalPath": "/job/x/Data-Engineer_R1"}]})
    data = {"jobPostingInfo": {"jobDescription": "<p>Azure</p>", "location": "Budapest, Millennium Gardens"}}
    result = ats_detail.main([detail_item(job, data)])[0]["json"]
    assert result["location"] == "Budapest, Millennium Gardens"
    assert result["description"] == "Azure"


def test_failed_detail_keeps_the_job_without_description() -> None:
    """Ha a részlet nem jött meg (429, Cloudflare), az állás leírás nélkül megy tovább."""
    job = parsed_job(WORKDAY, {"total": 1, "jobPostings": [{"title": "Data Engineer", "externalPath": "/job/Budapest/Data-Engineer_R1", "locationsText": "Budapest"}]})
    fields = dict(job)
    fields["error"] = {"message": "429"}
    result = ats_detail.main([{"json": fields}])[0]["json"]
    assert result["description"] == ""
    assert result["title"] == "Data Engineer"


def test_marker_passes_through_the_detail_node() -> None:
    """A „nincs új állás” jelző változatlanul megy tovább."""
    output = ats_detail.main([{"json": {"__empty": True, "atsStatusz": [], "error": {"message": "invalid url"}}}])
    assert output == [{"json": {"__empty": True}}]


# --- Status file ---------------------------------------------------------------------


def test_status_file_has_the_day_and_the_companies() -> None:
    """A státuszfájl neve a napot tartalmazza, a tartalma a cégenkénti sorokat."""
    statuses = [{"ceg": "Opella", "hibak": ["429"]}]
    output = ats_status.main([{"json": {"__empty": True, "atsStatusz": statuses}}], now=datetime(2026, 12, 15, 21, 30))
    fields = output[0]["json"]
    assert fields["filename"] == "ats_2026-12-15.json"
    assert json.loads(fields["tartalom"]) == {"datum": "2026-12-15", "cegek": statuses}


# --- Workflow and config ---------------------------------------------------------------


def targets(workflow: dict, source: str) -> list[tuple[str, int]]:
    """Egy node kimenetének céljai a workflow-ban.

    Parameters
    ----------
    workflow : dict
        A workflow.
    source : str
        A forrás node neve.

    Returns
    -------
    list[tuple[str, int]]
        (cél node, bemenet) párok.
    """
    found = []
    for link in workflow["connections"][source]["main"][0]:
        found.append((link["node"], link["index"]))
    return found


def test_collector_joins_the_ats_branch_before_the_dedupe() -> None:
    """Az ATS-ág a látott-listát is megkapja, és a „Minden forras” merge-ben csatlakozik."""
    workflow = workflow_collector.build_workflow("/data", "allasfigyelo0001", "x", "p", "w")
    assert ("ATS-listak + latott-lista", 0) in targets(workflow, "Latott-lista JSON")
    assert targets(workflow, "Profession + levelek") == [("Minden forras", 0)]
    assert targets(workflow, "ATS-leiras kinyerese") == [("Minden forras", 1)]
    assert targets(workflow, "Minden forras") == [("Duplikatumok kiszurese", 0)]
    assert ("ATS-statusz", 0) in targets(workflow, "ATS-allasok szurese")


def test_company_list_is_inside_the_workflow() -> None:
    """A cégek listája a workflow-ban van (Set node), nem futás közben olvasott fájl.

    Az n8n csak az allasfigyelo/ adatmappából olvashat; a 2026-12-19-i próba a repóbeli
    fájlnál állt volna le.
    """
    workflow = workflow_collector.build_workflow("/data", "allasfigyelo0001", "x", "p", "w")
    node = None
    for candidate in workflow["nodes"]:
        if candidate["name"] == "ATS cegek":
            node = candidate
    assert node["type"] == "n8n-nodes-base.set"
    config = json.loads(node["parameters"]["jsonOutput"])
    output = ats_urls.main([{"json": config}])
    assert len(output) > 20
    # No file node reads the config at run time.
    for candidate in workflow["nodes"]:
        file_selector = candidate["parameters"].get("fileSelector") or ""
        assert "ats_cegek.json" not in file_selector


def node_named(workflow: dict, name: str) -> dict:
    """Egy node a workflow-ból, név szerint.

    Parameters
    ----------
    workflow : dict
        A workflow.
    name : str
        A node neve.

    Returns
    -------
    dict
        A node.
    """
    for node in workflow["nodes"]:
        if node["name"] == name:
            return node
    raise AssertionError(name)


def test_post_and_get_lists_go_to_separate_nodes() -> None:
    """A Workday (POST) nyers JSON-törzzsel megy, a többi (GET) törzs nélkül (próbák, 2026-12-19)."""
    workflow = workflow_collector.build_workflow("/data", "allasfigyelo0001", "x", "p", "w")
    branches = workflow["connections"]["ATS POST keres?"]["main"]
    true_targets = []
    for link in branches[0]:
        true_targets.append(link["node"])
    false_targets = []
    for link in branches[1]:
        false_targets.append(link["node"])
    assert true_targets == ["ATS-lista letoltese (POST)", "ATS POST + keres"]
    assert false_targets == ["ATS-lista letoltese (GET)", "ATS GET + keres"]

    post = node_named(workflow, "ATS-lista letoltese (POST)")["parameters"]
    assert post["method"] == "POST"
    assert post["sendBody"] is True
    # JSON body from the parsed text: the text itself was encoded twice (Workday 500),
    # and a raw body gave the answer back as a stream object instead of text.
    assert post["contentType"] == "json"
    assert post["jsonBody"] == "={{ JSON.parse($json.body) }}"
    assert post["options"]["batching"]["batch"]["batchInterval"] == 5000
    get = node_named(workflow, "ATS-lista letoltese (GET)")["parameters"]
    assert "sendBody" not in get
    assert get["options"]["batching"]["batch"]["batchInterval"] == 2000


def test_each_method_gets_at_least_a_marker() -> None:
    """Csak GET-es cégeknél a POST-ág is kap egy jelzőt, hogy ne álljon meg."""
    output = ats_urls.main([{"json": {"cegek": [GREENHOUSE]}}])
    methods = []
    for item in output:
        methods.append((item["json"]["method"], item["json"].get("__empty", False)))
    assert methods == [("GET", False), ("POST", True)]


def test_company_config_is_valid() -> None:
    """Minden cégnek van neve, ismert rendszere és kulcsa; a Workday-cégeknek szűrője is."""
    config = json.loads((ROOT / "config" / "ats_cegek.json").read_text(encoding="utf-8"))
    names = set()
    for company in config["cegek"]:
        assert company["rendszer"] in ("greenhouse", "lever", "smartrecruiters", "workday")
        assert company["kulcs"]
        assert company["nev"] not in names
        names.add(company["nev"])
        if company["rendszer"] == "workday":
            assert company["wd"] and company["oldal"] and company["szuro"]


def test_alias_seed_is_up_to_date() -> None:
    """A dbt cégnév-tábla a configból készült, és naprakész."""
    assert ats_aliases.main(["--check"]) == 0
    rows = ats_aliases.alias_rows({"cegek": [{"nev": "Bosch", "mas_nevek": ["Bosch Hungary"]}]})
    assert rows == [("bosch", "Bosch"), ("bosch hungary", "Bosch")]
