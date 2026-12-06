"""Valódi node-bemeneteket és -kimeneteket nyer ki a mentett n8n-futásokból tesztfixture-nek.

Az n8n a legutóbbi futásokat a ~/.n8n/database.sqlite-ban tartja, `flatted`
formátumban. Ez a szkript visszaalakítja őket, és minden érintett Code node-hoz
kiírja, milyen elemeket kapott és adott vissza. A parity tesztek a Python-változatokat
ezekkel a felvett JavaScript-kimenetekkel vetik össze.

A fixture-ökben letöltött hirdetések és e-mailek vannak, ezért nincsenek a git-ben.

Használat: python scripts/extract_fixtures.py <futás_azonosító> [<futás_azonosító> ...]
"""

import json
import pathlib
import sqlite3
import sys

DB = pathlib.Path.home() / ".n8n" / "database.sqlite"
OUT = pathlib.Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "real"


def revive(table: list, revived: list[bool], index: int) -> object:
    """Visszaállít egy `flatted` táblabeli értéket, a hivatkozásait is.

    A `flatted` minden objektumot és listát a tábla egy sorába tesz, és a
    hivatkozásokat a sor számával (szövegként) írja.

    Parameters
    ----------
    table : list
        A teljes `flatted` tábla.
    revived : list[bool]
        Soronként jelzi, hogy az a sor már vissza lett-e állítva.
    index : int
        A visszaállítandó sor száma.

    Returns
    -------
    object
        A visszaállított érték.
    """
    value = table[index]
    if not isinstance(value, (dict, list)):
        return value
    if revived[index]:
        return value
    revived[index] = True
    if isinstance(value, dict):
        keys = list(value.keys())
    else:
        keys = range(len(value))
    for key in keys:
        if isinstance(value[key], str):
            row_number = int(value[key])
            value[key] = revive(table, revived, row_number)
    return value


def flatted_parse(text: str) -> object:
    """Minimális olvasó az n8n által használt `flatted` JSON-kódoláshoz.

    Parameters
    ----------
    text : str
        A `flatted` szöveg.

    Returns
    -------
    object
        A visszaállított adat (a tábla 0. sora).
    """
    table = json.loads(text)
    revived = [False] * len(table)
    return revive(table, revived, 0)


def node_items(run_data: dict, name: str) -> list[dict] | None:
    """Egy node első futásának kimeneti elemei.

    Parameters
    ----------
    run_data : dict
        A futás runData része.
    name : str
        A node neve.

    Returns
    -------
    list[dict] | None
        Az elemek csak a json részükkel, vagy None, ha a node nem futott.
    """
    runs = run_data.get(name) or []
    if not runs:
        return None
    data = runs[0].get("data") or {}
    main_outputs = data.get("main") or [[]]
    first_output = main_outputs[0] or []
    items = []
    for item in first_output:
        items.append({"json": item.get("json", {})})
    return items


def main(execution_ids: list[int]) -> None:
    """A megadott futásokból fixture-fájlokat ír a tests/fixtures/real mappába.

    Parameters
    ----------
    execution_ids : list[int]
        Az n8n-futások azonosítói.
    """
    con = sqlite3.connect(DB)
    OUT.mkdir(parents=True, exist_ok=True)
    for exec_id in execution_ids:
        query = "select e.workflowId, d.data, d.workflowData from execution_entity e join execution_data d on d.executionId = e.id where e.id = ?"
        wf_id, raw, nodes = con.execute(query, (exec_id,)).fetchone()
        execution = flatted_parse(raw)
        run_data = execution["resultData"]["runData"]
        workflow = json.loads(nodes)

        # Which nodes feed each node.
        parents = {}
        for source, outputs in workflow["connections"].items():
            for branch in outputs.get("main", []):
                for connection in branch or []:
                    parents.setdefault(connection["node"], []).append(source)

        result = {"execution": exec_id, "workflow": wf_id, "nodes": {}}
        for node in workflow["nodes"]:
            if node["type"] != "n8n-nodes-base.code" or node.get("disabled"):
                continue
            name = node["name"]
            output = node_items(run_data, name)
            if output is None:
                continue
            inputs = []
            for parent in parents.get(name, []):
                parent_items = node_items(run_data, parent) or []
                inputs.extend(parent_items)
            result["nodes"][name] = {"input": inputs, "output": output}

        # Outputs of every node, so that `$('Node')` references can be rebuilt.
        all_outputs = {}
        for name in run_data:
            all_outputs[name] = node_items(run_data, name)
        result["all_outputs"] = all_outputs

        target = OUT / f"{wf_id}_{exec_id}.json"
        target.write_text(json.dumps(result, ensure_ascii=False))
        node_names = ", ".join(result["nodes"])
        print(target.name, "->", node_names)


if __name__ == "__main__":
    ids = []
    for argument in sys.argv[1:]:
        ids.append(int(argument))
    main(ids)
