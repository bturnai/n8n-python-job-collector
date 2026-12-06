"""Legenerálja az állásértesítő e-maileket mentő n8n-workflow-t (linkedinmail0001).

Egy IMAP-trigger három feladót figyel. Utána egy If node kettéválasztja a leveleket:

  IMAP-trigger (LinkedIn, NoFluffJobs, Indeed)
    -> „LinkedIn level?”
         igen -> linkedin_mail.py -> allasfigyelo/linkedin/<fájl>   (a 21:40-es Claude-feladat
                 olvassa, 2026-10-18 óta változatlanul)
              -> alert_mail.py    -> allasfigyelo/levelek/<fájl>    (2026-12-06 óta: így a
                 LinkedIn-állások is az adatbázisba kerülnek)
         nem  -> alert_mail.py    -> allasfigyelo/levelek/<fájl>    (a 21:30-as gyűjtő
                 olvassa, mail_parse.py)

A LinkedIn-ág megtartja a node-azonosítóit és -neveit, így pontosan úgy működik,
mint korábban. A trigger is megtartja az azonosítóját; a sync.py átviszi a mentett
postafiók-pozícióját (lastMessageUid) az új névre.

Használat:
  python scripts/workflow_mail.py --data-dir MAPPA --out FÁJL
  python scripts/sync.py push linkedinmail0001 --from FÁJL
"""

import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import sync

WORKFLOW_ID = "linkedinmail0001"
NAME = "Allasertesito levelek mentese (LinkedIn, NoFluffJobs, Indeed)"
IMAP_CREDENTIAL = {"id": "uZGvcpm7uuvjoGnF", "name": "IMAP account"}

LINKEDIN_SENDER = "jobalerts-noreply@linkedin.com"
# The senders of the real NoFluffJobs and Indeed alerts (2026-11-12 - 11-14).
NOFLUFFJOBS_SENDER = "notifications@nofluffjobs.com"
INDEED_SENDER = "donotreply@jobalert.indeed.com"


def imap_search() -> str:
    """Az IMAP-keresés: olvasatlan ÉS (LinkedIn VAGY (NoFluffJobs VAGY Indeed)).

    Az IMAP OR-ja pontosan két részt fogad, ezért egymásba ágyazott. Az IMAP-könyvtár ezt csinálja belőle:
      UNSEEN OR (FROM "jobalerts-...") (OR (FROM "notifications@...") (FROM "donotreply@..."))

    Returns
    -------
    str
        A keresés JSON-szövegként.
    """
    other_senders = ["OR", ["FROM", NOFLUFFJOBS_SENDER], ["FROM", INDEED_SENDER]]
    any_sender = ["OR", ["FROM", LINKEDIN_SENDER], other_senders]
    return json.dumps(["UNSEEN", any_sender])


def is_linkedin_node(x: int, y: int) -> dict:
    """If node, amely igaz, ha a feladó címe tartalmazza a "linkedin.com"-ot.

    Ugyanaz a paraméterformátum, mint az anyagkeszito0001 workflow If node-jáé (typeVersion 2.3).

    Parameters
    ----------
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
        "leftValue": "={{ $json.from.value[0].address }}",
        "rightValue": "linkedin.com",
        "operator": {"type": "string", "operation": "contains"},
    }
    options = {"caseSensitive": False, "leftValue": "", "typeValidation": "loose", "version": 3}
    conditions = {"options": options, "conditions": [condition], "combinator": "and"}
    return {
        "id": "mailif01",
        "name": "LinkedIn level?",
        "type": "n8n-nodes-base.if",
        "typeVersion": 2.3,
        "position": [x, y],
        "parameters": {"conditions": conditions, "options": {}},
    }


def to_text_node(node_id: str, name: str, x: int, y: int) -> dict:
    """Egy „Convert to File” node, amely a tartalom mezőt szövegfájllá alakítja.

    Parameters
    ----------
    node_id : str
        A node azonosítója.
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
    options = {"encoding": "utf8", "fileName": "={{ $json.filename }}"}
    return {
        "id": node_id,
        "name": name,
        "type": "n8n-nodes-base.convertToFile",
        "typeVersion": 1.1,
        "position": [x, y],
        "parameters": {"operation": "toText", "sourceProperty": "tartalom", "options": options},
    }


def write_node(node_id: str, name: str, x: int, y: int, folder: str, code_node: str) -> dict:
    """Egy „Read/Write Files” node, amely a fájlt a code_node által adott néven menti.

    Parameters
    ----------
    node_id : str
        A node azonosítója.
    name : str
        A node neve.
    x : int
        A node vízszintes helye a szerkesztőben.
    y : int
        A node függőleges helye a szerkesztőben.
    folder : str
        A célmappa.
    code_node : str
        A Code node neve, amelynek a filename mezőjét használja.

    Returns
    -------
    dict
        Az n8n node leírása.
    """
    # {{{{ and }}}} in an f-string give {{ and }}, the n8n expression brackets.
    file_name = f"={folder}/{{{{ $('{code_node}').item.json.filename }}}}"
    return {
        "id": node_id,
        "name": name,
        "type": "n8n-nodes-base.readWriteFile",
        "typeVersion": 1.1,
        "position": [x, y],
        "parameters": {"operation": "write", "options": {}, "fileName": file_name},
    }


def link(target: str) -> list[dict]:
    """Egy kapcsolat a target node első bemenetére.

    Parameters
    ----------
    target : str
        A cél node neve.

    Returns
    -------
    list[dict]
        Az n8n kapcsolatlistája egy elemmel.
    """
    return [{"node": target, "type": "main", "index": 0}]


def build_workflow(data_dir: str) -> dict:
    """Összeállítja a teljes workflow-t.

    Parameters
    ----------
    data_dir : str
        Az allasfigyelo mappa.

    Returns
    -------
    dict
        Az n8n workflow leírása.
    """
    data_dir = data_dir.rstrip("/")
    imap_options = {"customEmailConfig": imap_search(), "forceReconnect": 60, "trackLastMessageId": True}
    imap_trigger = {
        "id": "imap0001",
        "name": "Allasertesito levelek figyelese",
        "type": "n8n-nodes-base.emailReadImap",
        "typeVersion": 2.2,
        "position": [0, 0],
        "credentials": {"imap": IMAP_CREDENTIAL},
        "parameters": {"postProcessAction": "read", "format": "resolved", "options": imap_options},
    }
    # LinkedIn: the nodes and ids of the original workflow.
    linkedin_code = {
        "id": "licode01",
        "name": "Level kimentese",
        "type": "n8n-nodes-base.code",
        "typeVersion": 2,
        "position": [480, -120],
        "parameters": {"language": "pythonNative", "pythonCode": sync.build("linkedin_mail")},
    }
    # NoFluffJobs and Indeed.
    alert_code = {
        "id": "alcode01",
        "name": "Ertesito level kimentese",
        "type": "n8n-nodes-base.code",
        "typeVersion": 2,
        "position": [480, 120],
        "parameters": {"language": "pythonNative", "pythonCode": sync.build("alert_mail")},
    }
    nodes = [
        imap_trigger,
        is_linkedin_node(240, 0),
        linkedin_code,
        to_text_node("licnv01", "Szoveggé alakitas", 720, -120),
        write_node("liwrt01", "Fajl mentese", 960, -120, f"{data_dir}/linkedin", "Level kimentese"),
        alert_code,
        to_text_node("alcnv01", "Ertesito szoveggé alakitas", 720, 120),
        write_node("alwrt01", "Ertesito fajl mentese", 960, 120, f"{data_dir}/levelek", "Ertesito level kimentese"),
    ]

    connections = {
        "Allasertesito levelek figyelese": {"main": [link("LinkedIn level?")]},
        # The If node has two outputs: [0] true, [1] false. A LinkedIn mail (true) goes
        # to both save nodes: one for the 21:40 Claude task, one for the collector.
        "LinkedIn level?": {"main": [link("Level kimentese") + link("Ertesito level kimentese"), link("Ertesito level kimentese")]},
        "Level kimentese": {"main": [link("Szoveggé alakitas")]},
        "Szoveggé alakitas": {"main": [link("Fajl mentese")]},
        "Ertesito level kimentese": {"main": [link("Ertesito szoveggé alakitas")]},
        "Ertesito szoveggé alakitas": {"main": [link("Ertesito fajl mentese")]},
    }
    return {
        "id": WORKFLOW_ID,
        "name": NAME,
        "active": False,
        "nodes": nodes,
        "connections": connections,
        "settings": {"executionOrder": "v1", "binaryMode": "separate"},
    }


def main(argv: list[str]) -> None:
    """Megírja a workflow JSON-fájlját.

    Parameters
    ----------
    argv : list[str]
        A parancssori argumentumok (--data-dir, --out).
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", required=True, help="the allasfigyelo folder")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    workflow = build_workflow(args.data_dir)
    text = json.dumps([workflow], ensure_ascii=False, indent=1)
    pathlib.Path(args.out).write_text(text)
    print(f"{args.out}: {len(workflow['nodes'])} nodes")


if __name__ == "__main__":
    main(sys.argv[1:])
