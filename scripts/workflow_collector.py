"""Legenerálja a napi állásgyűjtő n8n-workflow-ját, a Python node-okkal.

Az n8n kezeli a triggereket, a HTTP-letöltéseket és a fájlműveleteket; minden
átalakítás egy Python Code node, amit a `sync.build` épít a `nodes/` mappából. A
JavaScript-változat két olyan n8n-funkcióra támaszkodott, ami Python node-oknál nincs,
ezért a gráf ezeket kifejezetten megépíti:

* `$getWorkflowStaticData` (futások közt megőrzött állapot) -> a duplikátumszűrő
  állapota a `<data-dir>/allapot/latott.json`-ban van, a futás elején beolvasva, a
  végén kiírva.
* `$('Másik node')` (egy másik node kimenetének olvasása) -> Merge node-ok kapcsolják
  össze minden HTTP-választ az őt kérő elemmel, pozíció szerint.

Három forrás-ág fut párhuzamosan: a profession.hu, az értesítő levelek (levelek/), és
2026-12-14 óta a cégek saját állásrendszerei (ATS: Greenhouse, Lever, SmartRecruiters,
Workday; a cégek listája a config/ats_cegek.json). A cégek listája generáláskor egy Set
node-ba kerül, nem futás közben olvassuk: az n8n csak az allasfigyelo/ adatmappából
olvashat fájlt (N8N_RESTRICT_FILE_ACCESS_TO), a config pedig a repóban van. Új cég után
ezért a workflow-t újra kell generálni és feltölteni (sync.py push --from). Az ATS-ág lépései:

    cégek -> lista-kérések -> letöltés -> szűrés (+ látott-lista) -> részlet letöltése -> leírás
                                                     └-> státuszfájl (allapot/ats_<nap>.json)

Használat:
  python scripts/workflow_collector.py --data-dir MAPPA --out FÁJL
      [--id ID] [--name NÉV] [--webhook-path ÚTVONAL] [--no-schedule] [--ats-config FÁJL]
"""

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import sync

# An honest client name, not a browser imitation: since 2026-10-31 profession.hu's firewall
# blocks requests that claim to be Chrome but do not behave like one.
USER_AGENT = "allasfigyelo/1.0 (+https://github.com/bturnai/n8n-python-job-collector)"
ACCEPT_LANGUAGE = {"name": "Accept-Language", "value": "hu-HU,hu;q=0.9"}
ACCEPT_JSON = {"name": "Accept", "value": "application/json"}
ATS_CONFIG = ROOT / "config" / "ats_cegek.json"


def python_node(name: str, module: str, x: int, y: int) -> dict:
    """Egy Python Code node a nodes/<module>.py kódjával.

    Parameters
    ----------
    name : str
        A node neve.
    module : str
        A modul neve a nodes/ mappában.
    x : int
        A node vízszintes helye a szerkesztőben.
    y : int
        A node függőleges helye a szerkesztőben.

    Returns
    -------
    dict
        Az n8n node leírása.
    """
    code = sync.build(module)
    return {
        "name": name,
        "type": "n8n-nodes-base.code",
        "typeVersion": 2,
        "position": [x, y],
        "parameters": {"language": "pythonNative", "pythonCode": code},
    }


def http_node(name: str, x: int, y: int, accept_header: dict, interval: int | None = None) -> dict:
    """Egy HTTP Request node, amely a bejövő elem url-jét tölti le szövegként.

    Parameters
    ----------
    name : str
        A node neve.
    x : int
        A node vízszintes helye a szerkesztőben.
    y : int
        A node függőleges helye a szerkesztőben.
    accept_header : dict
        A User-Agent mellé küldött második fejléc.
    interval : int | None, optional
        Szünet ezredmásodpercben két kérés között.

    Returns
    -------
    dict
        Az n8n node leírása.
    """
    batch = {"batchSize": 1}
    if interval:
        # Be polite to the sites: one request every `interval` milliseconds.
        batch["batchInterval"] = interval
    headers = [{"name": "User-Agent", "value": USER_AGENT}, accept_header]
    options = {
        "batching": {"batch": batch},
        "response": {"response": {"responseFormat": "text"}},
        "timeout": 30000,
    }
    return {
        "name": name,
        "type": "n8n-nodes-base.httpRequest",
        "typeVersion": 4.2,
        "position": [x, y],
        "onError": "continueRegularOutput",
        "parameters": {
            "url": "={{ $json.url }}",
            "sendHeaders": True,
            "headerParameters": {"parameters": headers},
            "options": options,
        },
    }


def ats_companies_node(name: str, x: int, y: int, config_path: str) -> dict:
    """Egy Set node, amely a cégek listáját (config/ats_cegek.json) egy elemként adja tovább.

    A fájl tartalma generáláskor kerül a node-ba. Futás közben nem olvasható: az n8n
    csak az allasfigyelo/ adatmappából olvashat (a 2026-12-19-i próbafuttatás így állt le).

    Parameters
    ----------
    name : str
        A node neve.
    x : int
        A node vízszintes helye a szerkesztőben.
    y : int
        A node függőleges helye a szerkesztőben.
    config_path : str
        Az ats_cegek.json útvonala.

    Returns
    -------
    dict
        Az n8n node leírása.
    """
    config_text = pathlib.Path(config_path).read_text(encoding="utf-8")
    # Parse and dump again: an invalid file fails here, at generation, not at 21:30.
    config = json.loads(config_text)
    return {
        "name": name,
        "type": "n8n-nodes-base.set",
        "typeVersion": 3.4,
        "position": [x, y],
        "parameters": {"mode": "raw", "jsonOutput": json.dumps(config, ensure_ascii=False), "options": {}},
    }


def is_post_node(name: str, x: int, y: int) -> dict:
    """If node: igaz ág a POST-kérések (Workday), hamis ág a GET-kérések.

    Ugyanaz a paraméterformátum, mint a levélmentő „LinkedIn level?” node-jáé (typeVersion 2.3).

    Parameters
    ----------
    name : str
        A node neve.
    x : int
        A node vízszintes helye a szerkesztőben.
    y : int
        A node függőleges helye a szerkesztőben.

    Returns
    -------
    dict
        Az n8n node leírása.
    """
    condition = {
        "id": "c1",
        "leftValue": "={{ $json.method }}",
        "rightValue": "POST",
        "operator": {"type": "string", "operation": "equals"},
    }
    options = {"caseSensitive": True, "leftValue": "", "typeValidation": "loose", "version": 3}
    conditions = {"options": options, "conditions": [condition], "combinator": "and"}
    return {
        "name": name,
        "type": "n8n-nodes-base.if",
        "typeVersion": 2.3,
        "position": [x, y],
        "parameters": {"conditions": conditions, "options": {}},
    }


def ats_post_node(name: str, x: int, y: int) -> dict:
    """Az ATS-listák POST-node-ja (Workday), JSON-törzzsel.

    Amit a próbafuttatások mutattak (2026-12-19), és ezért van így:
      * GET és POST egy node-ban nem megy: a "sendBody" kifejezésként nem érvényesült, állandó
        törzzsel pedig a GET-kérések is vittek egy "" törzset (Greenhouse 403, Lever 400,
        SmartRecruiters 500). Ezért külön node a GET és a POST.
      * "json" törzs a kész JSON-szövegből: az n8n még egyszer kódolta (Workday 500).
      * "raw" törzs: a kérés jó volt, de a választ az n8n szöveg helyett egy belső
        stream-objektumként adta vissza.
      * A működő forma: "json" törzs, a szöveg JSON.parse-szal objektummá alakítva.
    Két kérés között 5 másodperc: a sok próbakérés után a Workday 429-cel válaszolt.

    Parameters
    ----------
    name : str
        A node neve.
    x : int
        A node vízszintes helye a szerkesztőben.
    y : int
        A node függőleges helye a szerkesztőben.

    Returns
    -------
    dict
        Az n8n node leírása.
    """
    node = http_node(name, x, y, ACCEPT_JSON, interval=5000)
    parameters = node["parameters"]
    parameters["method"] = "POST"
    parameters["sendBody"] = True
    parameters["contentType"] = "json"
    parameters["specifyBody"] = "json"
    parameters["jsonBody"] = "={{ JSON.parse($json.body) }}"
    return node


def merge_node(name: str, x: int, y: int, by_position: bool) -> dict:
    """Egy Merge node: pozíció szerint párosít, vagy egymás után fűzi a bemeneteket.

    Parameters
    ----------
    name : str
        A node neve.
    x : int
        A node vízszintes helye a szerkesztőben.
    y : int
        A node függőleges helye a szerkesztőben.
    by_position : bool
        True: pozíció szerinti párosítás; False: az alapértelmezett hozzáfűzés.

    Returns
    -------
    dict
        Az n8n node leírása.
    """
    params = {}
    if by_position:
        params = {"mode": "combine", "combineBy": "combineByPosition", "options": {}}
    return {"name": name, "type": "n8n-nodes-base.merge", "typeVersion": 3.2, "position": [x, y], "parameters": params}


def to_text_node(name: str, x: int, y: int, field: str, filename_expr: str) -> dict:
    """Egy „Convert to File” node, amely egy szövegmezőt fájllá alakít.

    Parameters
    ----------
    name : str
        A node neve.
    x : int
        A node vízszintes helye a szerkesztőben.
    y : int
        A node függőleges helye a szerkesztőben.
    field : str
        A fájlba írandó mező.
    filename_expr : str
        A fájlnév vagy az azt adó n8n-kifejezés.

    Returns
    -------
    dict
        Az n8n node leírása.
    """
    options = {"encoding": "utf8", "fileName": filename_expr}
    return {
        "name": name,
        "type": "n8n-nodes-base.convertToFile",
        "typeVersion": 1.1,
        "position": [x, y],
        "parameters": {"operation": "toText", "sourceProperty": field, "options": options},
    }


def write_node(name: str, x: int, y: int, path_expr: str) -> dict:
    """Egy „Read/Write Files” node, amely a megadott útvonalra ír.

    Parameters
    ----------
    name : str
        A node neve.
    x : int
        A node vízszintes helye a szerkesztőben.
    y : int
        A node függőleges helye a szerkesztőben.
    path_expr : str
        Az útvonal vagy az azt adó n8n-kifejezés.

    Returns
    -------
    dict
        Az n8n node leírása.
    """
    return {
        "name": name,
        "type": "n8n-nodes-base.readWriteFile",
        "typeVersion": 1.1,
        "position": [x, y],
        "parameters": {"operation": "write", "fileName": path_expr, "options": {}},
    }


def build_workflow(data_dir: str, wf_id: str, name: str, webhook_path: str, webhook_id: str, schedule: bool = True, ats_config: str = str(ATS_CONFIG)) -> dict:
    """Összeállítja a teljes gyűjtő-workflow-t.

    Parameters
    ----------
    data_dir : str
        A napi álláslisták mappája.
    wf_id : str
        A workflow azonosítója.
    name : str
        A workflow neve.
    webhook_path : str
        A kézi indító webhook útvonala.
    webhook_id : str
        A webhook azonosítója.
    schedule : bool, optional
        Ha True, egy napi 21:30-as időzítő is bekerül.
    ats_config : str, optional
        Az ATS-cégek listája (config/ats_cegek.json); a tartalma a workflow-ba kerül.

    Returns
    -------
    dict
        Az n8n workflow leírása.
    """
    data_dir = data_dir.rstrip("/")
    state_path = f"{data_dir}/allapot/latott.json"
    alert_dir = f"{data_dir}/levelek"
    # {{{{ and }}}} in an f-string give {{ and }}, the n8n expression brackets.
    report_path = f"={data_dir}/{{{{ $('Riport osszeallitasa').item.json.filename }}}}"
    ats_status_path = f"={data_dir}/allapot/{{{{ $('ATS-statusz').item.json.filename }}}}"
    json_path = f"={data_dir}/{{{{ $('Riport osszeallitasa').item.json.jsonFilename }}}}"
    nodes = [
        {"name": "Kezi inditas", "type": "n8n-nodes-base.manualTrigger", "typeVersion": 1, "position": [-448, 208], "parameters": {}},
        {
            "name": "Webhook inditas",
            "type": "n8n-nodes-base.webhook",
            "typeVersion": 2,
            "position": [-448, -224],
            "webhookId": webhook_id,
            "parameters": {"path": webhook_path, "options": {}},
        },
        # De-duplication state
        {
            "name": "Latott-lista beolvasasa",
            "type": "n8n-nodes-base.readWriteFile",
            "typeVersion": 1.1,
            "position": [-224, 640],
            "parameters": {"fileSelector": state_path, "options": {}},
        },
        {
            "name": "Latott-lista JSON",
            "type": "n8n-nodes-base.extractFromFile",
            "typeVersion": 1.1,
            "position": [0, 640],
            "parameters": {"operation": "fromJson", "options": {}},
        },
        # profession.hu
        python_node("Keresesi URL-ek", "search_urls", 0, 0),
        http_node("Talalati oldalak letoltese", 224, 0, ACCEPT_LANGUAGE, interval=1200),
        merge_node("Oldalak + keresesek", 448, 0, by_position=True),
        merge_node("Oldalak + latott-lista", 672, 0, by_position=False),
        python_node("Uj allasok szurese", "filter_new", 896, 0),
        http_node("Reszletes oldal letoltese", 1120, 0, ACCEPT_LANGUAGE, interval=1200),
        merge_node("Allas + reszletes oldal", 1344, 0, by_position=True),
        python_node("Hirdetes-szoveg kinyerese", "extract_text", 1568, 0),
        python_node("Duplikatumok kiszurese", "dedupe", 2016, 224),
        merge_node("Riport + latott-lista", 2240, 224, by_position=False),
        python_node("Riport osszeallitasa", "report", 2464, 224),
        to_text_node("Szoveggé alakitas", 2688, 0, "markdown", "={{ $json.filename }}"),
        write_node("Riport mentese", 2912, 0, report_path),
        to_text_node("JSON alakitas", 2688, 224, "jsonTartalom", "={{ $json.jsonFilename }}"),
        write_node("JSON mentese", 2912, 224, json_path),
        to_text_node("Latott-lista alakitas", 2688, 448, "latottTartalom", "latott.json"),
        write_node("Latott-lista mentese", 2912, 448, state_path),
        # NoFluffJobs and Indeed alert e-mails, saved by the mail workflow
        # (alert_mail.py). An empty folder must not stop the run: the read node
        # then fails with "No file(s) found" (tested 2026-11-14), so both file
        # nodes go on with an error item, and mail_parse.py skips it.
        {
            "name": "Ertesito levelek beolvasasa",
            "type": "n8n-nodes-base.readWriteFile",
            "typeVersion": 1.1,
            "position": [0, 864],
            "alwaysOutputData": True,
            "onError": "continueRegularOutput",
            "parameters": {"fileSelector": f"{alert_dir}/*.json", "options": {}},
        },
        {
            "name": "Ertesito levelek JSON",
            "type": "n8n-nodes-base.extractFromFile",
            "typeVersion": 1.1,
            "position": [224, 864],
            "alwaysOutputData": True,
            "onError": "continueRegularOutput",
            "parameters": {"operation": "fromJson", "options": {}},
        },
        merge_node("Levelek + latott-lista", 672, 864, by_position=False),
        python_node("Ertesito levelek feldolgozasa", "mail_parse", 896, 864),
        merge_node("Profession + levelek", 1792, 0, by_position=False),
        # The companies' own job systems (ATS), from config/ats_cegek.json.
        ats_companies_node("ATS cegek", 224, 1088, ats_config),
        python_node("ATS-listak keresei", "ats_urls", 448, 1088),
        is_post_node("ATS POST keres?", 672, 1088),
        # Workday (POST, with a JSON body) and the others (GET, no body) in separate nodes.
        ats_post_node("ATS-lista letoltese (POST)", 896, 992),
        merge_node("ATS POST + keres", 1120, 992, by_position=True),
        http_node("ATS-lista letoltese (GET)", 896, 1184, ACCEPT_JSON, interval=2000),
        merge_node("ATS GET + keres", 1120, 1184, by_position=True),
        merge_node("ATS-listak + keresek", 1344, 1088, by_position=False),
        merge_node("ATS-listak + latott-lista", 1568, 1088, by_position=False),
        python_node("ATS-allasok szurese", "ats_parse", 1792, 1088),
        # Workday answered the quick test requests with 429: 3 seconds between details.
        http_node("ATS-leiras letoltese", 2016, 1088, ACCEPT_JSON, interval=3000),
        merge_node("ATS-allas + leiras", 2240, 1088, by_position=True),
        python_node("ATS-leiras kinyerese", "ats_detail", 2464, 1088),
        python_node("ATS-statusz", "ats_status", 2016, 1312),
        to_text_node("ATS-statusz alakitas", 2240, 1312, "tartalom", "={{ $json.filename }}"),
        write_node("ATS-statusz mentese", 2464, 1312, ats_status_path),
        merge_node("Minden forras", 2016, 0, by_position=False),
    ]
    starts = ["Keresesi URL-ek", "Latott-lista beolvasasa", "Ertesito levelek beolvasasa", "ATS cegek"]
    triggers = ["Kezi inditas", "Webhook inditas"]
    if schedule:
        daily_rule = {"interval": [{"field": "days", "triggerAtHour": 21, "triggerAtMinute": 30}]}
        schedule_trigger = {
            "name": "Minden nap 21:30",
            "type": "n8n-nodes-base.scheduleTrigger",
            "typeVersion": 1.2,
            "position": [-448, 0],
            "parameters": {"rule": daily_rule},
        }
        nodes.insert(0, schedule_trigger)
        triggers.insert(0, "Minden nap 21:30")
    # enumerate() gives the position too: 0, 1, 2, ...
    for index, node in enumerate(nodes):
        node["id"] = f"{wf_id[:8]}-{index:04d}"

    # (source node, target node, target input), or with a 4th item: the source output.
    links = []
    for trigger in triggers:
        for start in starts:
            links.append((trigger, start, 0))
    links.extend([
        ("Latott-lista beolvasasa", "Latott-lista JSON", 0),
        ("Keresesi URL-ek", "Talalati oldalak letoltese", 0),
        ("Keresesi URL-ek", "Oldalak + keresesek", 0),
        ("Talalati oldalak letoltese", "Oldalak + keresesek", 1),
        ("Latott-lista JSON", "Oldalak + latott-lista", 0),
        ("Oldalak + keresesek", "Oldalak + latott-lista", 1),
        ("Oldalak + latott-lista", "Uj allasok szurese", 0),
        ("Uj allasok szurese", "Reszletes oldal letoltese", 0),
        ("Uj allasok szurese", "Allas + reszletes oldal", 0),
        ("Reszletes oldal letoltese", "Allas + reszletes oldal", 1),
        ("Allas + reszletes oldal", "Hirdetes-szoveg kinyerese", 0),
        ("Latott-lista JSON", "Riport + latott-lista", 0),
        ("Duplikatumok kiszurese", "Riport + latott-lista", 1),
        ("Riport + latott-lista", "Riport osszeallitasa", 0),
        ("Riport osszeallitasa", "Szoveggé alakitas", 0),
        ("Szoveggé alakitas", "Riport mentese", 0),
        ("Riport osszeallitasa", "JSON alakitas", 0),
        ("JSON alakitas", "JSON mentese", 0),
        ("Riport osszeallitasa", "Latott-lista alakitas", 0),
        ("Latott-lista alakitas", "Latott-lista mentese", 0),
        ("Ertesito levelek beolvasasa", "Ertesito levelek JSON", 0),
        ("Latott-lista JSON", "Levelek + latott-lista", 0),
        ("Ertesito levelek JSON", "Levelek + latott-lista", 1),
        ("Levelek + latott-lista", "Ertesito levelek feldolgozasa", 0),
        ("Hirdetes-szoveg kinyerese", "Profession + levelek", 0),
        ("Ertesito levelek feldolgozasa", "Profession + levelek", 1),
        # ATS branch.
        ("ATS cegek", "ATS-listak keresei", 0),
        ("ATS-listak keresei", "ATS POST keres?", 0),
        # The If node's output 0 is "true" (POST), output 1 is "false" (GET):
        # (source node, target node, target input, source output).
        ("ATS POST keres?", "ATS-lista letoltese (POST)", 0, 0),
        ("ATS POST keres?", "ATS POST + keres", 0, 0),
        ("ATS-lista letoltese (POST)", "ATS POST + keres", 1),
        ("ATS POST keres?", "ATS-lista letoltese (GET)", 0, 1),
        ("ATS POST keres?", "ATS GET + keres", 0, 1),
        ("ATS-lista letoltese (GET)", "ATS GET + keres", 1),
        ("ATS GET + keres", "ATS-listak + keresek", 0),
        ("ATS POST + keres", "ATS-listak + keresek", 1),
        ("Latott-lista JSON", "ATS-listak + latott-lista", 0),
        ("ATS-listak + keresek", "ATS-listak + latott-lista", 1),
        ("ATS-listak + latott-lista", "ATS-allasok szurese", 0),
        ("ATS-allasok szurese", "ATS-leiras letoltese", 0),
        ("ATS-allasok szurese", "ATS-allas + leiras", 0),
        ("ATS-leiras letoltese", "ATS-allas + leiras", 1),
        ("ATS-allas + leiras", "ATS-leiras kinyerese", 0),
        ("ATS-allasok szurese", "ATS-statusz", 0),
        ("ATS-statusz", "ATS-statusz alakitas", 0),
        ("ATS-statusz alakitas", "ATS-statusz mentese", 0),
        # Every source together, then the in-run de-duplication.
        ("Profession + levelek", "Minden forras", 0),
        ("ATS-leiras kinyerese", "Minden forras", 1),
        ("Minden forras", "Duplikatumok kiszurese", 0),
    ])
    connections = {}
    for link in links:
        source, target, index = link[0], link[1], link[2]
        # Most nodes have one output (0); the If node also has output 1 (false).
        output = 0
        if len(link) == 4:
            output = link[3]
        source_entry = connections.setdefault(source, {"main": [[]]})
        while len(source_entry["main"]) <= output:
            source_entry["main"].append([])
        source_entry["main"][output].append({"node": target, "type": "main", "index": index})

    return {
        "id": wf_id,
        "name": name,
        "active": False,
        "nodes": nodes,
        "connections": connections,
        # binaryMode: the published workflow has it; without it the pushed version lost it.
        "settings": {"executionOrder": "v1", "binaryMode": "separate"},
    }


def main(argv: list[str]) -> None:
    """Megírja a workflow JSON-fájlját.

    Parameters
    ----------
    argv : list[str]
        A parancssori argumentumok.
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", required=True, help="folder of the daily job lists")
    parser.add_argument("--out", required=True)
    parser.add_argument("--id", default="allasfigyelo0001")
    parser.add_argument("--name", default="Allasfigyelo - profession.hu")
    parser.add_argument("--webhook-path", default="allasfigyelo-inditas")
    parser.add_argument("--webhook-id", default="a11a5f19-0000-4000-8000-000000000001")
    parser.add_argument("--no-schedule", action="store_true")
    parser.add_argument("--ats-config", default=str(ATS_CONFIG), help="the ATS company list")
    args = parser.parse_args(argv)
    schedule = not args.no_schedule
    workflow = build_workflow(args.data_dir, args.id, args.name, args.webhook_path, args.webhook_id, schedule=schedule, ats_config=args.ats_config)
    text = json.dumps([workflow], ensure_ascii=False, indent=1)
    pathlib.Path(args.out).write_text(text)
    print(f"{args.out}: {len(workflow['nodes'])} nodes")


if __name__ == "__main__":
    main(sys.argv[1:])
