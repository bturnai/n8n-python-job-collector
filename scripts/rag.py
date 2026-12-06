"""RAG a pontozóhoz: a modell lát néhány hasonló hirdetést, amelyről Bálint már döntött.

Egy pontozandó hirdetésnél lépésről lépésre:

  1. Megkeresi a leghasonlóbb hirdetéseket a kézzel címkézett TANÍTÓ hirdetések
     között (scripts/embed.py: minden hirdetés egy 384 számból álló lista, és a
     hasonló hirdetések számai is hasonlók).
  2. Mindegyikből rövid szöveg lesz: cím, a leírás eleje és Bálint döntése.
  3. Ezek a szövegek a hirdetés elé kerülnek a promptban, így a modell előbb látja,
     hogyan döntött Bálint a hasonló hirdetéseknél, és csak utána dönt az újról.

Kipróbálás egy hirdetésen:   python scripts/rag.py <job_id>
Pontozás vele:               python scripts/llm_score.py score --prompt v5 --rag --run 1 --batch
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

# Only for the type hints: psycopg is not installed in the GitHub test run.
if TYPE_CHECKING:
    from psycopg import Connection

# How much of each example's description the model sees. Until 2026-11-13 the
# collector stored at most 2200 characters, so this was all of it; since then the
# descriptions run to the end of the posting and this cuts the longer ones. With 600, half of the train postings lost their
# requirements section (median start: character 621), and his decisions turn on it
# (seniority, language, student job). Five full examples cost about 5 cents per
# 61 postings x 3 runs on Haiku.
EXAMPLE_CHARS = 2200

# How many examples one posting gets.
K = 5

# Two postings this similar (1.0 = identical) are treated as the same posting.
NEAR_DUPLICATE = 0.99

# The first line of the examples block. It tells the model that the examples only
# show how Bálint decides; the written rules in the system prompt come first.
HEADER = "Postings similar in topic that he has already decided on. They show how he decides; the rules above still decide, not these examples."


def format_example(number: int, posting: dict, label: str) -> str:
    """Egy példa három sor szövegként.

    Parameters
    ----------
    number : int
        A példa sorszáma.
    posting : dict
        A hirdetés (title, description).
    label : str
        Bálint döntése a hirdetésről.

    Returns
    -------
    str
        Például format_example(1, {"title": "Junior Data Analyst", "description": "SQL, Power BI"}, "jelentkeznék"):

            Example 1, his decision: jelentkeznék
            Title: Junior Data Analyst
            Description: SQL, Power BI
    """
    description = posting["description"]
    if description is None:
        description = ""
    else:
        description = description[:EXAMPLE_CHARS]
    first_line = f"Example {number}, his decision: {label}"
    title_line = f"Title: {posting['title']}"
    description_line = f"Description: {description}"
    return first_line + "\n" + title_line + "\n" + description_line


def format_examples(examples: list[tuple[dict, str]]) -> str:
    """A teljes példablokk: a fejléc, utána a sorszámozott példák.

    A részek között egy üres sor van.

    Parameters
    ----------
    examples : list[tuple[dict, str]]
        (hirdetés, címke) párok, a leghasonlóbb hirdetés elöl.

    Returns
    -------
    str
        A blokk; példák nélkül nincs blokk, csak "".
    """
    if len(examples) == 0:
        return ""

    parts = [HEADER]
    number = 1
    for posting, label in examples:
        parts.append(format_example(number, posting, label))
        number = number + 1

    # "\n\n".join(parts) glues the parts together with an empty line between them.
    return "\n\n".join(parts)


def pick_examples(neighbours: list[tuple[str, float]], k: int = K) -> list[str]:
    """Kiválasztja, mely szomszédokat láthatja a modell.

    A legalább NEAR_DUPLICATE hasonlóságú szomszéd gyakorlatilag ugyanaz a hirdetés,
    ezért mindig kimarad: Bálint döntésével együtt megmutatva elárulná a választ. (A
    valódi adatban az „Irodai feladatok - Diákmunka” kétszer szerepel, a tanító- és a
    teszthalmazban is, 1,000-es hasonlósággal.) A napi használatban ez szinte semmit
    nem veszít: a gyűjtő már kiszűri az azonos céggel és címmel újra feladott hirdetéseket.

    Parameters
    ----------
    neighbours : list[tuple[str, float]]
        (job_id, hasonlóság) párok, a leghasonlóbb elöl, például
        [("3038067", 0.968), ("3006727", 0.948), ...].
    k : int, optional
        Legfeljebb ennyit tart meg.

    Returns
    -------
    list[str]
        A megtartott job_id-k, ugyanabban a sorrendben.
    """
    ids = []
    for job_id, similarity in neighbours:
        if similarity < NEAR_DUPLICATE:
            ids.append(job_id)
        if len(ids) == k:
            break
    return ids


def train_candidates(split: dict[str, dict[str, str]]) -> list[str]:
    """Azok a job_id-k, ahonnan a példák jöhetnek: csak tanító hirdetések, rendezve.

    Egy teszthirdetés a címkéjével együtt elárulná a választ (ugyanaz a szivárgás,
    mint a szakdolgozat 96%-a).

    Parameters
    ----------
    split : dict[str, dict[str, str]]
        Az eval/split.csv sorai job_id szerint.

    Returns
    -------
    list[str]
        A tanító hirdetések job_id-i, rendezve.
    """
    ids = []
    for job_id, row in split.items():
        if row["split"] == "train":
            ids.append(job_id)
    ids.sort()
    return ids


def labelled_candidates(split: dict[str, dict[str, str]]) -> list[str]:
    """Minden címkézett job_id, rendezve: a leave-one-out kiértékelés és a napi használat példakészlete.

    Itt az összes döntése lehet példa. A pontozott hirdetés sosem a saját példája:
    a nearest() kihagyja, a pick_examples() pedig kiszűri a majdnem-duplikátumokat
    (ugyanannak a hirdetésnek az újrafeladását).

    Parameters
    ----------
    split : dict[str, dict[str, str]]
        Az eval/split.csv sorai job_id szerint.

    Returns
    -------
    list[str]
        Az összes címkézett job_id, rendezve.
    """
    # list() of a dict gives its keys.
    ids = list(split)
    ids.sort()
    return ids


def examples_for(conn: Connection, job_id: str, split: dict[str, dict[str, str]], pool: str = "train", embedding: str = "text") -> str:
    """Egy hirdetés példablokkja, készen a promptba.

    Parameters
    ----------
    conn : Connection
        Az adatbázis-kapcsolat.
    job_id : str
        A pontozandó hirdetés.
    split : dict[str, dict[str, str]]
        Az eval/split.csv sorai job_id szerint, például
        {"3038067": {"label": "talán", "split": "train"}, ...}.
    pool : str, optional
        "train": példák csak a tanítóhalmazból (a tanító/teszt kiértékeléshez);
        "all": példák minden címkézett hirdetésből (leave-one-out, napi használat).
    embedding : str, optional
        Mivel mérjük a hasonlóságot. "text": a teljes hirdetésszöveg embeddingjei;
        "profile": a Claude-profilok embeddingjei (scripts/posting_profile.py).
        Csak a szomszédok kiválasztása változik; a megmutatott példák ugyanolyanok.

    Returns
    -------
    str
        A példablokk.
    """
    from embed import MODEL, PROFILE_KEY, nearest
    from llm_score import load_postings

    # Step 1: the postings the examples may come from.
    if pool == "all":
        candidates = labelled_candidates(split)
    else:
        candidates = train_candidates(split)

    # Step 2: the most similar candidates, from the database. We ask for a few more
    # than K, in case some are skipped as near-duplicates in step 3.
    key = MODEL
    if embedding == "profile":
        key = PROFILE_KEY
    neighbours = nearest(conn, job_id, candidates, K + 5, key)

    # Step 3: the ones we show.
    chosen_ids = pick_examples(neighbours, K)

    # Step 4: their title and description from the database, and Bálint's label
    # from split.csv, turned into text.
    postings_by_id = {}
    for posting in load_postings(conn, chosen_ids):
        postings_by_id[posting["id"]] = posting

    examples = []
    for chosen_id in chosen_ids:
        posting = postings_by_id[chosen_id]
        label = split[chosen_id]["label"]
        examples.append((posting, label))
    return format_examples(examples)


def examples_for_all(conn: Connection, postings: list[dict], split: dict[str, dict[str, str]], pool: str = "train", embedding: str = "text") -> dict[str, str]:
    """Minden pontozandó hirdetés példablokkja.

    Parameters
    ----------
    conn : Connection
        Az adatbázis-kapcsolat.
    postings : list[dict]
        A pontozandó hirdetések.
    split : dict[str, dict[str, str]]
        Az eval/split.csv sorai job_id szerint.
    pool : str, optional
        "train" vagy "all", mint az examples_for()-nál.
    embedding : str, optional
        "text" vagy "profile", mint az examples_for()-nál.

    Returns
    -------
    dict[str, str]
        job_id → példablokk.
    """
    blocks = {}
    for posting in postings:
        job_id = posting["id"]
        blocks[job_id] = examples_for(conn, job_id, split, pool, embedding)
    return blocks


def main(argv: list[str]) -> int:
    """Kiírja egy hirdetés példablokkját:  python scripts/rag.py <job_id>

    Parameters
    ----------
    argv : list[str]
        A parancssori argumentumok; az első a job_id.

    Returns
    -------
    int
        A kilépési kód: 0 siker, 2 hiányzó job_id.
    """
    from llm_score import connect, read_split

    if len(argv) == 0:
        print("Usage: python scripts/rag.py <job_id>")
        return 2
    job_id = argv[0]
    with connect() as conn:
        print(examples_for(conn, job_id, read_split()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
