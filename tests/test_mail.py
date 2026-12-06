"""A LinkedIn-, NoFluffJobs- és Indeed-állásértesítő e-mailek tesztjei (alert_mail.py, mail_parse.py).

A kis bemenetek valódi értesítőkből vannak kivágva (2026-11-12 – 11-14). A végén lévő
tesztek a tests/fixtures/levelek/ valódi .eml fájljait olvassák (nincsenek a gitben: a
levelekben személyes követőlinkek vannak); ha a fájlok hiányoznak, ezek kimaradnak.
"""

import base64
import email
import json
import pathlib
import sys
from datetime import datetime
from email import policy

import alert_mail
import mail_parse
import pytest
from common import TZ

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

NOW = datetime(2026, 11, 14, 9, 30, tzinfo=TZ)
LETTERS = pathlib.Path(__file__).parent / "fixtures" / "levelek"
HAS_REAL_MAILS = len(list(LETTERS.glob("*.eml"))) > 0

INDEED_TEXT = """Indeed-állásértesítő
21 új állás: Data engineer

1-21 állás; 21 állás közül
A feltételeknek megfelelő találatok megtekintése az Indeed oldalán: https://hu.indeed.com/jobs?q=Data+engineer


Data Engineer
Sanofi - Budapest
Contribute to the Data Engineering community and stay up to date with emerging technologies.
Most adták fel
https://hu.indeed.com/rc/clk/dl?jk=03692789080e0ec7&from=ja&qd=abc&tk=xyz

Databricks Data Engineer
Nilfisk Production Kft. - Budapest 1117
Egyszerű jelentkezés
You report to the Head of Data Engineering.
1 napja
https://hu.indeed.com/rc/clk/dl?jk=2f46ec44e078489a&from=ja&qd=abc&tk=xyz

Python Platform Engineer (AI InfoSec)
Revolut - távmunka
5+ years of experience as a software engineer.
Most adták fel
https://hu.indeed.com/rc/clk/dl?jk=815f6cacb9df37e3&from=ja

Senior Data Architect
Esko - Jičín
As a Senior Data Architect, you will define the data foundation of Esko.
1 napja
https://cz.indeed.com/rc/clk/dl?jk=8f5211a8154d86f7&from=ja

Ne oszd meg másokkal ezt az e-mailt
Adatvédelmi szabályzat: https://hu.indeed.com/legal?hl=hu#privacy
"""


# The shape of a real LinkedIn alert (2026-12-05): the greeting, three jobs with
# different extra lines, the footer. Tracking codes and the name are left out.
LINKEDIN_TEXT = """Hi there,
Bosch Hungary is hiring for a Data Engineer gyakornok role. This is based on your alert for "adat elemzo".
Data Engineer gyakornok
Bosch Hungary
Budapest

3 connections
View job: https://www.linkedin.com/comm/jobs/view/4497316426/?trackingId=abc&trk=xyz

---------------------------------------------------------

Reporting & Analytics Professional
Tessero
Budapest, Hungary

1 connection
Apply with resume & profile
View job: https://www.linkedin.com/comm/jobs/view/4497303112/?trackingId=abc

---------------------------------------------------------

Üzletfejlesztési gyakornok
Egis Pharmaceuticals PLC
Budapest
View job: https://www.linkedin.com/comm/jobs/view/4482070913/?trackingId=abc

---------------------------------------------------------

See all jobs on LinkedIn:  https://www.linkedin.com/comm/jobs/search-results/?keywords=adat
Manage your job alerts:  https://www.linkedin.com/comm/jobs/alerts
"""

def click_link(address: str) -> str:
    """Egy NoFluffJobs kattintásszámláló link az address körül, mint a valódi levelekben.

    Parameters
    ----------
    address : str
        A cél cím.

    Returns
    -------
    str
        A link; a cél cím base64url-kódolva van benne.
    """
    code = base64.urlsafe_b64encode(address.encode()).decode().rstrip("=")
    return f"https://mail-link.nofluffjobs.com/click/6af7dda04338d9ce050827ae/{code}/6af371167e7452cf"


def nfj_row(title: str, salary: str, company: str, place: str, address: str) -> str:
    """Egy állás sora a NoFluffJobs-levél HTML-táblázatában.

    Parameters
    ----------
    title : str
        Az állás címe.
    salary : str
        A fizetés szövege.
    company : str
        A cég.
    place : str
        A helyszín, pl. "in Budapest".
    address : str
        Az állás oldalának címe.

    Returns
    -------
    str
        A táblázatsor HTML-je.
    """
    parts = [
        '<tr class="postings-table__item" style="x"> <td class="postings-table__item-logo">',
        '<img src="logo.jpg"> </td> <td class="postings-table__item-content">',
        f'<div class="posting-content"> <a href="{click_link(address)}" style="y">',
        f'<h1 class="posting-content__title" style="z"> {title} </h1>',
        f'<div class="salary-tech-container"><span class="salary-label" style="s"> {salary} </span></div>',
        f'<div><span style="c">{company}</span></div>',
        f'<div><span style="c">{place}</span></div> </a> </div> </td> </tr>',
    ]
    return "".join(parts)


def nfj_html() -> str:
    """Egy rövid NoFluffJobs-levél HTML-je, két állással és egy nem-állás linkkel.

    Returns
    -------
    str
        A levél HTML-je.
    """
    buying = nfj_row("Buying Specialist", "900 000 - 1 000 000 HUF", "Tessero", "in Budapest", "https://nofluffjobs.com/hu/job/buying-specialist-tessero-budapest?criteria=&utm_source=email")
    analyst = nfj_row("Junior Financial Analyst -Dutch speaking", "Check Salary Match", "Tech People Hungary", "in Budapest", "https://nofluffjobs.com/hu/job/junior-financial-analyst-dutch-speaking-tech-people-hungary-budapest-1?criteria=")
    subscribe = click_link("https://nofluffjobs.com/subscribe?utm_source=email")
    header = '<p>Beállított kritériumok: remote hybrid budapest junior</p><table class="postings-table">'
    footer = '</table><a href="' + subscribe + '">Összes állásajánlat megtekintése</a>'
    return header + buying + analyst + footer


NFJ_HTML = nfj_html()


def state(ids: tuple | list = (), keys: tuple | list = ()) -> dict:
    """A duplikátumszűrő állapota, ahogy a Latott-lista JSON node átadja.

    Parameters
    ----------
    ids : tuple | list, optional
        A már látott azonosítók.
    keys : tuple | list, optional
        A már látott "cég|cím" kulcsok.

    Returns
    -------
    dict
        Az n8n-elem.
    """
    return {"json": {"data": {"seenIds": list(ids), "seenKeys": list(keys)}}}


def saved(source: str, text: str = "", page: str = "") -> dict:
    """Egy mentett értesítőfájl, ahogy az „Extract from File” node továbbadja.

    Parameters
    ----------
    source : str
        A forrás, pl. "indeed".
    text : str, optional
        A levél szöveges része.
    page : str, optional
        A levél HTML-része.

    Returns
    -------
    dict
        Az n8n-elem.
    """
    return {"json": {"data": {"forras": source, "szoveg": text, "html": page}}}


# --- Indeed -----------------------------------------------------------------


def test_indeed_jobs_from_the_text_part() -> None:
    """Az Indeed-állások a levél szöveges részéből jönnek, mezőnként helyesen."""
    jobs = mail_parse.parse_indeed(INDEED_TEXT)
    ids = []
    for job in jobs:
        ids.append(job["id"])
    assert ids == ["indeed:03692789080e0ec7", "indeed:2f46ec44e078489a", "indeed:815f6cacb9df37e3", "indeed:8f5211a8154d86f7"]
    nilfisk = jobs[1]
    assert nilfisk["title"] == "Databricks Data Engineer"
    assert nilfisk["company"] == "Nilfisk Production Kft."
    assert nilfisk["location"] == "Budapest 1117"
    # "Egyszerű jelentkezés" and "1 napja" are labels, not part of the snippet.
    assert nilfisk["description"] == "You report to the Head of Data Engineering."
    assert nilfisk["url"] == "https://hu.indeed.com/viewjob?jk=2f46ec44e078489a"
    assert nilfisk["forras"] == "indeed"
    assert nilfisk["placeLabel"] == "Barmilyen (helyszini is)"


def test_indeed_remote_job_and_other_country_host() -> None:
    """A távmunka Tavmunka/Remote címkét kap; a más országos Indeed-host megmarad a linkben."""
    jobs = mail_parse.parse_indeed(INDEED_TEXT)
    assert jobs[2]["placeLabel"] == "Tavmunka/Remote"
    assert jobs[3]["url"] == "https://cz.indeed.com/viewjob?jk=8f5211a8154d86f7"


def test_indeed_windows_line_endings() -> None:
    """Windows-sorvégekkel is ugyanannyi állás jön ki."""
    jobs = mail_parse.parse_indeed(INDEED_TEXT.replace("\n", "\r\n"))
    assert len(jobs) == 4


def test_split_company_location_uses_the_last_dash() -> None:
    """A cég és a helyszín az utolsó " - " mentén válik szét."""
    assert mail_parse.split_company_location("Nilfisk Production Kft. - Budapest 1117") == ("Nilfisk Production Kft.", "Budapest 1117")
    assert mail_parse.split_company_location("A - B Kft. - Budapest") == ("A - B Kft.", "Budapest")
    assert mail_parse.split_company_location("Acme") == ("Acme", "")


# --- NoFluffJobs ------------------------------------------------------------


def test_decode_base64url_matches_the_base64_module() -> None:
    """A saját base64url-dekódoló ugyanazt adja, mint a base64 modul; rossz bemenetre ""."""
    for text in ["https://nofluffjobs.com/hu", "a", "ab", "abc", "árvíztűrő ?criteria=&x=1"]:
        code = base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")
        assert mail_parse.decode_base64url(code) == text
    assert mail_parse.decode_base64url("aHR0cHM6Ly9ub2ZsdWZmam9icy5jb20vaHU") == "https://nofluffjobs.com/hu"
    assert mail_parse.decode_base64url("not base64!") == ""


def test_nofluffjobs_address_drops_the_tracking_part() -> None:
    """Az állás címéből kimarad a követő rész; a nem-állás linkekből ""."""
    link = click_link("https://nofluffjobs.com/hu/job/buying-specialist-tessero-budapest?criteria=&utm_source=email")
    assert mail_parse.nofluffjobs_address(link) == "https://nofluffjobs.com/hu/job/buying-specialist-tessero-budapest"
    # Links that are not job links: subscribe page, phone number.
    assert mail_parse.nofluffjobs_address(click_link("https://nofluffjobs.com/subscribe")) == ""
    assert mail_parse.nofluffjobs_address("tel:+36%2030%20155%200341") == ""


def test_nofluffjobs_jobs_from_the_html() -> None:
    """A NoFluffJobs-állások a levél HTML-jéből jönnek, mezőnként helyesen."""
    jobs = mail_parse.parse_nofluffjobs(NFJ_HTML)
    assert len(jobs) == 2
    first = jobs[0]
    assert first == {
        "id": "nofluffjobs:buying-specialist-tessero-budapest",
        "title": "Buying Specialist",
        "company": "Tessero",
        "location": "Budapest",
        "placeLabel": "Barmilyen (helyszini is)",
        "url": "https://nofluffjobs.com/hu/job/buying-specialist-tessero-budapest",
        "techs": "",
        "description": "",
        "salaryInfo": "900 000 - 1 000 000 HUF",
        "forras": "nofluffjobs",
    }
    # "Check Salary Match" is a button text, not a salary.
    assert jobs[1]["salaryInfo"] == ""
    assert jobs[1]["company"] == "Tech People Hungary"


def test_clean_text_decodes_entities() -> None:
    """A szövegtisztító leveszi a tageket, feloldja az entitásokat, összevonja a szóközöket."""
    assert mail_parse.clean_text(" <b>R&amp;D</b>  Analyst ") == "R&D Analyst"


# --- LinkedIn ----------------------------------------------------------------


def test_linkedin_jobs_from_the_text_part() -> None:
    """A LinkedIn-állások a szöveges részből jönnek; a köszönés és az extra sorok kimaradnak."""
    jobs = mail_parse.parse_linkedin(LINKEDIN_TEXT)
    ids = []
    for job in jobs:
        ids.append(job["id"])
    assert ids == ["linkedin:4497316426", "linkedin:4497303112", "linkedin:4482070913"]
    assert jobs[0] == {
        "id": "linkedin:4497316426",
        "title": "Data Engineer gyakornok",
        "company": "Bosch Hungary",
        "location": "Budapest",
        "placeLabel": "Barmilyen (helyszini is)",
        "url": "https://www.linkedin.com/jobs/view/4497316426/",
        "techs": "",
        "description": "",
        "salaryInfo": "",
        "forras": "linkedin",
    }
    # "1 connection" and "Apply with resume & profile" are extra lines, not the location.
    assert jobs[1]["location"] == "Budapest, Hungary"
    # No extra line and no empty line before the link.
    assert jobs[2]["company"] == "Egis Pharmaceuticals PLC"


def test_linkedin_windows_line_endings() -> None:
    """Windows-sorvégekkel is ugyanazok az állások jönnek ki."""
    jobs = mail_parse.parse_linkedin(LINKEDIN_TEXT.replace("\n", "\r\n"))
    assert len(jobs) == 3
    assert jobs[1]["title"] == "Reporting & Analytics Professional"


def test_linkedin_mail_goes_to_the_linkedin_parser() -> None:
    """A "linkedin" forrású mentett levél a LinkedIn-olvasóhoz kerül; csak az adatos cím marad meg."""
    output = mail_parse.main([state(ids=["linkedin:4497316426"]), saved("linkedin", text=LINKEDIN_TEXT)])
    ids = []
    for item in output:
        ids.append(item["json"]["id"])
    # Bosch: seen. Üzletfejlesztési gyakornok: not a data title.
    assert ids == ["linkedin:4497303112"]


# --- The collector node -------------------------------------------------------


def test_main_keeps_new_data_jobs_only() -> None:
    """A gyűjtő node csak az új, adatos állásokat tartja meg."""
    seen = state(ids=["indeed:03692789080e0ec7"], keys=["esko|senior data architect"])
    output = mail_parse.main([seen, saved("indeed", text=INDEED_TEXT), saved("nofluffjobs", page=NFJ_HTML)])
    ids = []
    for item in output:
        ids.append(item["json"]["id"])
    # Sanofi: seen by id. Esko: seen by company|title. Buying Specialist: not a data title.
    assert ids == ["indeed:2f46ec44e078489a", "indeed:815f6cacb9df37e3", "nofluffjobs:junior-financial-analyst-dutch-speaking-tech-people-hungary-budapest-1"]


def test_main_keeps_a_job_once_when_two_mails_repeat_it() -> None:
    """Ha két levél ugyanazt az állást hozza, egyszer marad meg."""
    output = mail_parse.main([state(), saved("indeed", text=INDEED_TEXT), saved("indeed", text=INDEED_TEXT)])
    assert len(output) == 4


def test_main_sends_a_marker_when_the_folder_is_empty() -> None:
    """Üres mappánál a node egy __empty jelölőt ad tovább."""
    # The file nodes pass on an empty item (no file) or an error item.
    output = mail_parse.main([state(), {"json": {}}, {"json": {"error": "No binary data"}}])
    assert output == [{"json": {"__empty": True}}]


def test_main_skips_unknown_senders() -> None:
    """Az ismeretlen forrás kimarad."""
    assert mail_parse.main([state(), saved("egyeb", text=INDEED_TEXT)]) == [{"json": {"__empty": True}}]


# --- Saving the mail ------------------------------------------------------------


def imap_item(sender: str, subject: str = "2 új állásajánlat", text: str = "", page: str = "") -> dict:
    """Egy levél, ahogy az n8n IMAP-triggere továbbadja.

    Parameters
    ----------
    sender : str
        A feladó címe.
    subject : str, optional
        A tárgy.
    text : str, optional
        A szöveges rész.
    page : str, optional
        A HTML-rész.

    Returns
    -------
    dict
        Az n8n-elem.
    """
    sender_field = {"value": [{"address": sender}]}
    return {"json": {"subject": subject, "date": "2026-11-14T04:03:44.000Z", "text": text, "textHtml": page, "from": sender_field}}


def test_alert_mail_names_the_file_after_the_site() -> None:
    """A mentett fájl neve az oldallal kezdődik, a tartalom a levél adatai."""
    mails = [imap_item("notifications@nofluffjobs.com", page=NFJ_HTML), imap_item("donotreply@jobalert.indeed.com", text=INDEED_TEXT)]
    output = alert_mail.main(mails, now=NOW)
    names = []
    for item in output:
        names.append(item["json"]["filename"])
    assert names[0].startswith("nofluffjobs_2026-11-14_")
    assert names[0].endswith(".json")
    assert names[1].startswith("indeed_2026-11-14_")
    record = json.loads(output[1]["json"]["tartalom"])
    assert record["forras"] == "indeed"
    assert record["felado"] == "donotreply@jobalert.indeed.com"
    assert record["szoveg"] == INDEED_TEXT


def test_alert_mail_same_mail_same_file() -> None:
    """Ugyanaz a levél ugyanazt a fájlt adja."""
    first = alert_mail.main([imap_item("notifications@nofluffjobs.com", page=NFJ_HTML)], now=NOW)
    again = alert_mail.main([imap_item("notifications@nofluffjobs.com", page=NFJ_HTML)], now=NOW)
    assert first == again



def test_alert_mail_saves_linkedin_mails_too() -> None:
    """A LinkedIn-levél is mentődik, "linkedin" forrással és fájlnév-előtaggal."""
    output = alert_mail.main([imap_item("jobalerts-noreply@linkedin.com", text=LINKEDIN_TEXT)], now=NOW)
    assert output[0]["json"]["filename"].startswith("linkedin_2026-11-14_")
    record = json.loads(output[0]["json"]["tartalom"])
    assert record["forras"] == "linkedin"
    jobs = mail_parse.main([state(), {"json": {"data": record}}])
    assert len(jobs) == 2

def test_saved_mail_goes_through_the_parser() -> None:
    """alert_mail kimenete → fájl → mail_parse: ugyanazok az állások, mint közvetlenül."""
    output = alert_mail.main([imap_item("donotreply@jobalert.indeed.com", text=INDEED_TEXT)], now=NOW)
    record = json.loads(output[0]["json"]["tartalom"])
    jobs = mail_parse.main([state(), {"json": {"data": record}}])
    assert len(jobs) == 4


# --- Real mails (skipped without the local .eml files) ---------------------------


def real_mails() -> list[dict]:
    """A .eml fájlok úgy, ahogy az n8n IMAP-node továbbadja őket (subject, from, text, textHtml).

    Returns
    -------
    list[dict]
        Levelenként egy n8n-elem.
    """
    items = []
    for path in sorted(LETTERS.glob("*.eml")):
        with path.open("rb") as handle:
            message = email.message_from_binary_file(handle, policy=policy.default)
        plain = message.get_body(("plain",))
        page = message.get_body(("html",))
        text = ""
        if plain:
            text = plain.get_content()
        html_text = ""
        if page:
            html_text = page.get_content()
        sender = message["From"].addresses[0].addr_spec
        items.append({"json": {"subject": message["Subject"], "date": message["Date"], "from": {"value": [{"address": sender}]}, "text": text, "textHtml": html_text}})
    return items


def saved_records() -> list[dict]:
    """A valódi levelek alert_mail.py által mentett tartalma.

    Returns
    -------
    list[dict]
        Levelenként a mentett JSON.
    """
    saved_files = alert_mail.main(real_mails(), now=NOW)
    records = []
    for item in saved_files:
        records.append(json.loads(item["json"]["tartalom"]))
    return records


@pytest.mark.skipif(not HAS_REAL_MAILS, reason="no real alert mails in tests/fixtures/levelek")
def test_real_mails() -> None:
    """A valódi levelekből a tárgyukban jelzett számú, rendes állás jön ki."""
    records = saved_records()

    # Each mail's subject says how many jobs it lists ("21 új állás", "2 új állásajánlat").
    counts = {}
    for record in records:
        jobs = mail_parse.parse_mail(record)
        counts[record["targy"].strip()[:30]] = len(jobs)
        for job in jobs:
            assert job["id"]
            assert job["title"]
            assert job["company"]
            assert job["url"].startswith("https://")
            assert "tk=" not in job["url"]
            assert "mail-link" not in job["url"]
    assert sorted(counts.values()) == [1, 2, 21, 23]

    # One row checked field by field against the mail.
    sanofi = None
    for record in records:
        for job in mail_parse.parse_mail(record):
            if job["id"] == "indeed:03692789080e0ec7":
                sanofi = job
    assert sanofi["title"] == "Data Engineer"
    assert sanofi["company"] == "Sanofi"
    assert sanofi["location"] == "Budapest"
    assert sanofi["url"] == "https://hu.indeed.com/viewjob?jk=03692789080e0ec7"


# --- From mail to database row ----------------------------------------------------


def mail_to_rows(records: list[dict]) -> list[dict]:
    """Az esti út: mail_parse → dedupe → report → load_postgres.to_rows.

    Parameters
    ----------
    records : list[dict]
        Mentett értesítők tartalma.

    Returns
    -------
    list[dict]
        Az adatbázis-sorok.
    """
    import dedupe
    import load_postgres
    import report

    items = [state()]
    for record in records:
        items.append({"json": {"data": record}})
    jobs = mail_parse.main(items)
    kept = dedupe.main(jobs)
    output = report.main([state()] + kept, now=NOW)[0]["json"]
    daily = json.loads(output["jsonTartalom"])
    return load_postgres.to_rows(daily, output["jsonFilename"])


def test_alert_job_becomes_a_database_row() -> None:
    """Egy értesítőbeli állás helyes adatbázis-sor lesz."""
    rows = mail_to_rows([{"forras": "indeed", "szoveg": INDEED_TEXT, "html": ""}])
    nilfisk = None
    for row in rows:
        if row["id"] == "indeed:2f46ec44e078489a":
            nilfisk = row
    assert nilfisk["source"] == "indeed"
    assert nilfisk["title"] == "Databricks Data Engineer"
    assert nilfisk["company"] == "Nilfisk Production Kft."
    assert nilfisk["location"] == "Budapest 1117"
    assert nilfisk["place_label"] == "Barmilyen (helyszini is)"
    assert nilfisk["url"] == "https://hu.indeed.com/viewjob?jk=2f46ec44e078489a"
    assert nilfisk["salary_info"] is None
    assert nilfisk["collected_on"] == "2026-11-14"
    assert nilfisk["source_file"] == "allasok_2026-11-14.json"



def test_linkedin_job_becomes_a_database_row() -> None:
    """Egy LinkedIn-állás helyes adatbázis-sor lesz, leírás nélkül."""
    rows = mail_to_rows([{"forras": "linkedin", "szoveg": LINKEDIN_TEXT, "html": ""}])
    ids = []
    for row in rows:
        ids.append(row["id"])
    assert ids == ["linkedin:4497316426", "linkedin:4497303112"]
    assert rows[0]["source"] == "linkedin"
    assert rows[0]["url"] == "https://www.linkedin.com/jobs/view/4497316426/"
    assert rows[0]["description"] is None

@pytest.mark.skipif(not HAS_REAL_MAILS, reason="no real alert mails in tests/fixtures/levelek")
def test_real_mails_become_database_rows() -> None:
    """A valódi levelek adatos állásai adatbázis-sorok lesznek, mindkét forrásból."""
    rows = mail_to_rows(saved_records())
    sources = set()
    for row in rows:
        sources.add(row["source"])
    # 14 data jobs in the four mails: 13 from Indeed, 1 from NoFluffJobs.
    assert len(rows) == 14
    assert sources == {"indeed", "nofluffjobs"}


# --- The mail workflow (scripts/workflow_mail.py) ------------------------------


def mail_workflow() -> dict:
    """A levélmentő workflow a /data/allasfigyelo/ mappával.

    Returns
    -------
    dict
        Az n8n workflow.
    """
    import workflow_mail

    return workflow_mail.build_workflow("/data/allasfigyelo/")


def test_mail_workflow_routes_linkedin_and_the_other_alerts_apart() -> None:
    """A LinkedIn-levelek a Claude-feladat mappájába is mennek; a többi értesítő csak a gyűjtőébe."""
    workflow = mail_workflow()
    split = workflow["connections"]["LinkedIn level?"]["main"]
    # True: LinkedIn, to the Claude task's folder as before, and to the collector's folder.
    true_targets = []
    for target in split[0]:
        true_targets.append(target["node"])
    assert true_targets == ["Level kimentese", "Ertesito level kimentese"]
    # False: NoFluffJobs, Indeed.
    assert split[1][0]["node"] == "Ertesito level kimentese"
    paths = {}
    for node in workflow["nodes"]:
        if node["type"] == "n8n-nodes-base.readWriteFile":
            paths[node["name"]] = node["parameters"]["fileName"]
    assert paths["Fajl mentese"].startswith("=/data/allasfigyelo/linkedin/")
    assert paths["Ertesito fajl mentese"].startswith("=/data/allasfigyelo/levelek/")


def test_mail_workflow_watches_the_three_senders() -> None:
    """A trigger a három feladót figyeli, és a LinkedIn-node-ok megtartják az azonosítójukat."""
    workflow = mail_workflow()
    trigger = workflow["nodes"][0]
    search = json.loads(trigger["parameters"]["options"]["customEmailConfig"])
    other_senders = ["OR", ["FROM", "notifications@nofluffjobs.com"], ["FROM", "donotreply@jobalert.indeed.com"]]
    assert search == ["UNSEEN", ["OR", ["FROM", "jobalerts-noreply@linkedin.com"], other_senders]]
    # The LinkedIn nodes keep the ids of the original workflow.
    ids = set()
    for node in workflow["nodes"]:
        ids.add(node["id"])
    # "<=" on sets: every id on the left is in the set on the right.
    assert {"imap0001", "licode01", "licnv01", "liwrt01"} <= ids


def test_renamed_trigger_keeps_its_place_in_the_mailbox() -> None:
    """Az átnevezett trigger megtartja a postafiókban elért helyét."""
    import sync

    published = {
        "nodes": [{"id": "imap0001", "name": "LinkedIn levelek figyelese"}],
        "staticData": {"node:LinkedIn levelek figyelese": {"lastMessageUid": 103628}, "global": {"x": 1}},
    }
    sync.keep_trigger_state(published, [{"id": "imap0001", "name": "Allasertesito levelek figyelese"}])
    assert published["staticData"] == {"node:Allasertesito levelek figyelese": {"lastMessageUid": 103628}, "global": {"x": 1}}
