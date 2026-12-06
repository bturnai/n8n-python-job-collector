"""Claude-dal pontozza a kézzel címkézett hirdetéseket, és a raw.llm_scores táblába menti a döntéseket.

Mit csinál:
  split  - Bálint kézzel címkézett hirdetéseit tanítóhalmazra (ezen hangoljuk a
           promptot) és teszthalmazra (a végén egyszer pontozzuk) osztja. Egyszer kell futtatni.
  score  - elküldi a hirdetéseket Claude-nak a pontozó prompttal, és minden választ
           (döntés, pont, mellette, ellene, hiányzik) elment a PostgreSQL-be.
  score-new - a napi futás: a legújabb nap hirdetéseit (marts.mart_new_postings)
           pontozza a sima v7 prompttal, és megírja az llm_pontok_<nap>.json fájlt az esti átnézéshez.

    python scripts/llm_score.py split                                   # egyszer
    python scripts/llm_score.py score --model claude-haiku-5-5 --limit 10
    python scripts/llm_score.py score --prompt v5 --run 2 --batch       # egy futás megismétlése
    python scripts/llm_score.py score --prompt v5 --rag --batch         # RAG-példákkal
    python scripts/llm_score.py score-new --out ../allasfigyelo         # minden este

A kézi címkékkel való összevetés a scripts/llm_eval.py-ban van.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import pathlib
import random
import sys
import time
from typing import TYPE_CHECKING

# Only for the type hints: psycopg and anthropic are not installed in the GitHub test run.
if TYPE_CHECKING:
    import anthropic
    from psycopg import Connection

ROOT = pathlib.Path(__file__).resolve().parent.parent
# Local only: the labels are personal data.
EVAL_DIR = ROOT / "eval"
# Bálint's hand labels.
LABELS_FILE = EVAL_DIR / "labels.xlsx"
# Which posting is train and which is test.
SPLIT_FILE = EVAL_DIR / "split.csv"
# His profile, built from his CVs.
PROFILE_FILE = EVAL_DIR / "profile.md"
# The API key (git-ignored).
ENV_FILE = ROOT / "anthropic.env"
# The scoring rules, one file per version.
PROMPTS_DIR = ROOT / "prompts"

# The three answers the model may give.
DECISIONS = ["jelentkeznék", "talán", "nem"]

# 30% of the labelled postings are held back as the test set.
TEST_SHARE = 0.3

# The prompt version used when --prompt is not given. v5 was chosen by the eval
# (prompts/v2.txt ... v5.txt; what changed between them is in the README); v6 follows
# the data engineering / AI direction (2026-12-05); v7 adds one point for AI engineering
# roles (same day) and is the daily one since then.
DEFAULT_PROMPT = "v7"

# The shape the model's answer must have (a JSON schema). The API makes the model
# answer in exactly this shape, so the answer can always be read by code.
SCHEMA = {
    "type": "object",
    "properties": {
        # Reasons for.
        "pros": {"type": "array", "items": {"type": "string"}},
        # Reasons against.
        "cons": {"type": "array", "items": {"type": "string"}},
        # Requirements he lacks.
        "missing": {"type": "array", "items": {"type": "string"}},
        # Only these three values.
        "decision": {"type": "string", "enum": DECISIONS},
        # Fit, 1-10.
        "score": {"type": "integer"},
    },
    "required": ["pros", "cons", "missing", "decision", "score"],
    "additionalProperties": False,
}

SAVE = """insert into raw.llm_scores (job_id, model, prompt_version, effort, run, decision, score,
                                       pros, cons, missing, input_tokens, output_tokens, batch_id)
           values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
           on conflict (job_id, model, prompt_version, effort, run) do update set
               decision = excluded.decision, score = excluded.score, pros = excluded.pros,
               cons = excluded.cons, missing = excluded.missing,
               input_tokens = excluded.input_tokens, output_tokens = excluded.output_tokens,
               batch_id = excluded.batch_id, scored_at = now()"""

DAILY_SCORES = """select job_id, decision, score, missing from raw.llm_scores
                       where model = %s and prompt_version = %s and effort = %s and run = %s
                         and job_id = any(%s)"""


# --- The train / test split ----------------------------------------------------


def make_split(labels: dict[str, str], test_share: float, seed: int) -> dict[str, str]:
    """A címkézett hirdetéseket tanító- és teszthalmazra osztja.

    A felosztás rétegzett: minden döntésből ugyanakkora arány kerül a tesztbe. Sima
    véletlen felosztásnál a kevés „jelentkeznék” hirdetés mind az egyik oldalra kerülhetne.
    A seed miatt megismételhető: ugyanaz a seed mindig ugyanazt a felosztást adja.

    Parameters
    ----------
    labels : dict[str, str]
        job_id → döntés, például {"3038064": "talán", ...}.
    test_share : float
        A teszthalmaz aránya döntésenként.
    seed : int
        A véletlengenerátor kezdőértéke.

    Returns
    -------
    dict[str, str]
        job_id → "train" vagy "test".
    """
    rnd = random.Random(seed)
    split = {}
    for decision in DECISIONS:
        ids = []
        for job_id, label in labels.items():
            if label == decision:
                ids.append(job_id)
        ids.sort()
        rnd.shuffle(ids)

        test_edge = round(len(ids) * test_share)
        # enumerate() gives the position too: 0, 1, 2, ...
        for position, job_id in enumerate(ids):
            if position < test_edge:
                split[job_id] = "test"
            else:
                split[job_id] = "train"
    return split


def read_labels() -> dict[str, str]:
    """Bálint kézi címkéi az eval/labels.xlsx-ből.

    Returns
    -------
    dict[str, str]
        job_id → döntés; a még nem címkézett sorok kimaradnak.
    """
    from openpyxl import load_workbook

    sheet = load_workbook(LABELS_FILE, read_only=True).active
    rows = sheet.iter_rows(values_only=True)
    # The first row holds the column names.
    header = list(next(rows))
    decision_column = header.index("döntés")
    id_column = header.index("job_id")

    labels = {}
    for row in rows:
        decision = row[decision_column]
        # Rows he has not labelled yet are skipped.
        if decision in DECISIONS:
            labels[row[id_column]] = decision
    return labels


def read_split() -> dict[str, dict[str, str]]:
    """Beolvassa az eval/split.csv-t.

    Returns
    -------
    dict[str, dict[str, str]]
        job_id → {"job_id": ..., "label": ..., "split": "train"/"test"}.
    """
    split = {}
    with open(SPLIT_FILE, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            split[row["job_id"]] = row
    return split


# --- The prompt ------------------------------------------------------------------


def system_prompt(name: str) -> tuple[str, str]:
    """A rendszerprompt két része: a szabályok (prompts/<name>.txt) és a profilja.

    Parameters
    ----------
    name : str
        A prompt verziója, pl. "v7".

    Returns
    -------
    tuple[str, str]
        (szabályok, profil); a profilból a " [CONFIRM]" jelölők kikerülnek.
    """
    rubric = (PROMPTS_DIR / f"{name}.txt").read_text(encoding="utf-8")
    profile_text = PROFILE_FILE.read_text(encoding="utf-8")
    profile = profile_text.replace(" [CONFIRM]", "")
    return rubric, profile


def prompt_version(name: str, rubric: str, profile: str) -> str:
    """A pontos prompt neve, minden pont mellé eltárolva: például "v5-2d1d54b2".

    A 8 karakter a szöveg ujjlenyomata (hash). Ha akár egy karakter változik, az
    ujjlenyomat is változik, így minden tárolt pont a pontosan azt adó promptra mutat.

    Parameters
    ----------
    name : str
        A prompt verziója.
    rubric : str
        A szabályok szövege.
    profile : str
        A profil szövege.

    Returns
    -------
    str
        "<name>-<8 hexadecimális jegy>".
    """
    text = rubric + profile
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return f"{name}-{digest[:8]}"


def posting_message(posting: dict) -> str:
    """A hirdetés szövegként, soronként egy mező; az üres mezők kimaradnak.

    Parameters
    ----------
    posting : dict
        A hirdetés a load_postings()-ból.

    Returns
    -------
    str
        Például:

            Title: iREMS BI Developer
            Company: iREMS Hungary Kft.
            Location: Pest megye
            Description: ...
    """
    fields = [
        ("Title", posting["title"]),
        ("Company", posting["company"]),
        ("Location", posting["location"]),
        ("Work mode", posting["place_label"]),
        ("Salary", posting["salary_info"]),
        ("Tags", posting["techs"]),
        ("Description", posting["description"]),
    ]
    lines = []
    for name, value in fields:
        # Skips None and "".
        if value:
            lines.append(f"{name}: {value}")
    return "\n".join(lines)


def user_message(posting: dict, examples: str = "") -> str:
    """A felhasználói üzenet: a pontozandó hirdetés.

    RAG-gal előbb a példablokk jön (scripts/rag.py), utána a hirdetés.

    Parameters
    ----------
    posting : dict
        A hirdetés.
    examples : str, optional
        A példablokk; "" esetén nincs.

    Returns
    -------
    str
        Az üzenet szövege.
    """
    if examples == "":
        return posting_message(posting)
    return examples + "\n\n" + "Posting to decide on:\n" + posting_message(posting)


def request_params(model: str, effort: str, rubric: str, profile: str, posting: dict, examples: str = "") -> dict:
    """Minden, ami egy API-kéréshez kell.

    Parameters
    ----------
    model : str
        A modell neve.
    effort : str
        Az effort szint.
    rubric : str
        A szabályok szövege.
    profile : str
        A profil szövege; ez a rész cache-elődik.
    posting : dict
        A pontozandó hirdetés.
    examples : str, optional
        A RAG-példablokk.

    Returns
    -------
    dict
        A messages.create() argumentumai.
    """
    rules_block = {"type": "text", "text": rubric}
    profile_block = {"type": "text", "text": profile, "cache_control": {"type": "ephemeral"}}
    message = {"role": "user", "content": user_message(posting, examples)}
    output_format = {"type": "json_schema", "schema": SCHEMA}
    return {
        "model": model,
        "max_tokens": 8000,
        "system": [rules_block, profile_block],
        "messages": [message],
        "output_config": {"effort": effort, "format": output_format},
    }


def message_text(message: anthropic.types.Message) -> str:
    """A modell válaszának szövege.

    A "end_turn" stop_reason azt jelenti, hogy a modell befejezte a választ. Bármi más
    (pl. "max_tokens": kifutott a helyből) azt jelenti, hogy a válasz csonka lehet.

    Parameters
    ----------
    message : anthropic.types.Message
        Az API válasza.

    Returns
    -------
    str
        Az első szövegblokk.

    Raises
    ------
    ValueError
        Ha a válasz nem fejeződött be, vagy nincs benne szövegblokk.
    """
    if message.stop_reason != "end_turn":
        raise ValueError(f"stop_reason {message.stop_reason}")
    for block in message.content:
        if block.type == "text":
            return block.text
    raise ValueError("no text block in the answer")


def parse_verdict(text: str) -> dict:
    """A modell JSON-válasza szótárként.

    Az API már kikényszeríti a SCHEMA-t, de a kód újra ellenőriz: a pont tartománya
    nincs a sémában, és egy eltárolt rossz érték csendben elrontaná a kiértékelést.

    Parameters
    ----------
    text : str
        A válasz szövege.

    Returns
    -------
    dict
        A döntés (pros, cons, missing, decision, score).

    Raises
    ------
    ValueError
        Ha a döntés nem a három érték egyike, vagy a pont nem 1 és 10 közé esik.
    """
    verdict = json.loads(text)
    if verdict["decision"] not in DECISIONS:
        raise ValueError(f"{verdict['decision']} is not acceptable decision")
    if verdict["score"] < 1 or verdict["score"] > 10:
        raise ValueError(f"{verdict['score']} outside the acceptable range")
    return verdict


# --- The database ------------------------------------------------------------------


def load_env() -> None:
    """Beolvassa az API-kulcsot az anthropic.env-ből a környezetbe, kiírás nélkül."""
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.strip().partition("=")
        if separator and name:
            os.environ.setdefault(name, value)


def connect() -> Connection:
    """Kapcsolat a jobs adatbázishoz (vagy a DATABASE_URL-ben megadotthoz).

    Returns
    -------
    Connection
        Nyitott psycopg-kapcsolat.
    """
    import psycopg

    dsn = os.environ.get("DATABASE_URL", "dbname=jobs")
    return psycopg.connect(dsn)


def load_postings(conn: Connection, ids: list[str]) -> list[dict]:
    """Az adott azonosítójú hirdetések a raw.job_postings-ból.

    A sorok az adatbázis sorrendjében jönnek, nem feltétlenül az ids sorrendjében.

    Parameters
    ----------
    conn : Connection
        Az adatbázis-kapcsolat.
    ids : list[str]
        A hirdetések azonosítói.

    Returns
    -------
    list[dict]
        Hirdetésenként egy szótár.
    """
    rows = conn.execute(
        """
        select
            id,
            title,
            company,
            location,
            place_label,
            salary_info,
            techs,
            description
        from
            raw.job_postings
        where
            id = any(%s)
        """,
        (list(ids),),
    ).fetchall()
    keys = ["id", "title", "company", "location", "place_label", "salary_info", "techs", "description"]
    postings = []
    for row in rows:
        # zip pairs each key with its value.
        postings.append(dict(zip(keys, row)))
    return postings


def total_input_tokens(usage: anthropic.types.Usage) -> int:
    """Egy kérés összes bemeneti tokenje, a cache-ből olvasottakkal és oda írtakkal együtt.

    Parameters
    ----------
    usage : anthropic.types.Usage
        A message.usage; a két cache-mező None, ha nem volt cache.

    Returns
    -------
    int
        Például input 200, cache read 800, cache creation None → 1000.
    """
    total = usage.input_tokens
    if usage.cache_creation_input_tokens is not None:
        total += usage.cache_creation_input_tokens
    if usage.cache_read_input_tokens is not None:
        total += usage.cache_read_input_tokens
    return total


def save(conn: Connection, job_id: str, model: str, version: str, effort: str, run: int, verdict: dict, usage: anthropic.types.Usage, batch_id: str | None = None) -> None:
    """Elment egy döntést a raw.llm_scores táblába.

    (Hirdetés, modell, promptverzió, effort, futás) kombinációnként egy sor. Ha a sor
    már létezik (ugyanazt a futást újra pontoztuk), felülíródik, nem kerül be még egyszer:
    ugyanannak a kétszeri futtatása sosem okoz duplikátumot.

    Parameters
    ----------
    conn : Connection
        Az adatbázis-kapcsolat.
    job_id : str
        A hirdetés.
    model : str
        A modell neve.
    version : str
        A promptverzió (prompt_version() kimenete, esetleg utótaggal).
    effort : str
        Az effort szint.
    run : int
        A futás sorszáma.
    verdict : dict
        A parse_verdict() eredménye.
    usage : anthropic.types.Usage
        A tokenhasználat.
    batch_id : str | None, optional
        A batch azonosítója, ha batch-ben futott.
    """
    input_tokens = total_input_tokens(usage)
    pros = json.dumps(verdict["pros"], ensure_ascii=False)
    cons = json.dumps(verdict["cons"], ensure_ascii=False)
    missing = json.dumps(verdict["missing"], ensure_ascii=False)
    values = (job_id, model, version, effort, run, verdict["decision"], verdict["score"], pros, cons, missing, input_tokens, usage.output_tokens, batch_id)
    conn.execute(SAVE, values)


# --- Scoring: one by one, or as a batch ------------------------------------------------


def score_sync(client: anthropic.Anthropic, conn: Connection, postings: list[dict], model: str, effort: str, run: int, rubric: str, profile: str, version: str, examples: dict[str, str]) -> None:
    """Egyesével pontozza a hirdetéseket: minden kérés megvárja a válaszát. Teljes ár.

    Parameters
    ----------
    client : anthropic.Anthropic
        Az API-kliens.
    conn : Connection
        Az adatbázis-kapcsolat.
    postings : list[dict]
        A pontozandó hirdetések.
    model : str
        A modell neve.
    effort : str
        Az effort szint.
    run : int
        A futás sorszáma.
    rubric : str
        A szabályok szövege.
    profile : str
        A profil szövege.
    version : str
        A promptverzió, amely alatt a pontok tárolódnak.
    examples : dict[str, str]
        job_id → RAG-példablokk; üres szótár RAG nélkül.
    """
    for posting in postings:
        job_id = posting["id"]
        params = request_params(model, effort, rubric, profile, posting, examples.get(job_id, ""))
        # ** passes the dict's items as arguments.
        message = client.messages.create(**params)
        try:
            verdict = parse_verdict(message_text(message))
        except (ValueError, KeyError) as error:
            print(f"  {job_id}: invalid answer ({error})", file=sys.stderr)
            continue
        save(conn, job_id, model, version, effort, run, verdict, message.usage)
        conn.commit()
        print(f"  {job_id}: {verdict['decision']} {verdict['score']} ({message.usage.input_tokens}+{message.usage.output_tokens} tokens)")


def batch_id_for(job_id: str) -> str:
    """Olyan kérésazonosító, amit a Batch API elfogad: csak betű, számjegy, _ és -, legfeljebb 64 hosszú.

    Parameters
    ----------
    job_id : str
        A hirdetés azonosítója.

    Returns
    -------
    str
        Például "remoteok:1136222" → "remoteok_1136222".
    """
    result = ""
    for ch in job_id:
        if (ch.isascii() and ch.isalnum()) or ch == "_" or ch == "-":
            result = result + ch
        else:
            result = result + "_"
    return result[:64]


def score_batch(client: anthropic.Anthropic, conn: Connection, postings: list[dict], model: str, effort: str, run: int, rubric: str, profile: str, version: str, examples: dict[str, str]) -> None:
    """Az összes hirdetést egy batch-ben pontozza: fél ár, de a válaszok később jönnek.

    1. Minden kérést egyszerre elküld.  2. Megvárja, amíg a batch véget ér.
    3. Kiolvassa és elmenti az eredményeket.

    Parameters
    ----------
    client : anthropic.Anthropic
        Az API-kliens.
    conn : Connection
        Az adatbázis-kapcsolat.
    postings : list[dict]
        A pontozandó hirdetések.
    model : str
        A modell neve.
    effort : str
        Az effort szint.
    run : int
        A futás sorszáma.
    rubric : str
        A szabályok szövege.
    profile : str
        A profil szövege.
    version : str
        A promptverzió, amely alatt a pontok tárolódnak.
    examples : dict[str, str]
        job_id → RAG-példablokk; üres szótár RAG nélkül.
    """
    # Step 1: send every request at once.
    requests = []
    job_id_by_request = {}
    for posting in postings:
        job_id = posting["id"]
        params = request_params(model, effort, rubric, profile, posting, examples.get(job_id, ""))
        request_id = batch_id_for(job_id)
        # One batch request: its id and the same params a direct call would get.
        requests.append({"custom_id": request_id, "params": params})
        job_id_by_request[request_id] = job_id
    batch = client.messages.batches.create(requests=requests)
    print(f"batch {batch.id} submitted; polling every 60 s", flush=True)

    # Step 2: ask every minute whether the batch has finished.
    while client.messages.batches.retrieve(batch.id).processing_status != "ended":
        time.sleep(60)

    # Step 3: the results, in any order; the request id says which posting each is.
    for result in client.messages.batches.results(batch.id):
        job_id = job_id_by_request[result.custom_id]
        # Errored, canceled or expired: not billed.
        if result.result.type != "succeeded":
            print(f"  {job_id}: {result.result.type}", file=sys.stderr)
            continue
        message = result.result.message
        try:
            verdict = parse_verdict(message_text(message))
        except (ValueError, KeyError) as error:
            print(f"  {job_id}: invalid answer ({error})", file=sys.stderr)
            continue
        save(conn, job_id, model, version, effort, run, verdict, message.usage, batch.id)
    conn.commit()


# --- The two commands ----------------------------------------------------------------


def cmd_split(args: argparse.Namespace) -> None:
    """python scripts/llm_score.py split: egyszer megírja az eval/split.csv-t.

    Parameters
    ----------
    args : argparse.Namespace
        A parancssori argumentumok (seed, force).
    """
    if SPLIT_FILE.exists() and not args.force:
        sys.exit(f"{SPLIT_FILE.name} already exists; the split is fixed (use --force to redo it)")
    labels = read_labels()
    split = make_split(labels, TEST_SHARE, args.seed)
    with open(SPLIT_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["job_id", "label", "split"])
        for job_id in sorted(split):
            writer.writerow([job_id, labels[job_id], split[job_id]])

    # Print how many postings of each decision went to each side.
    for part in ("train", "test"):
        counts = {}
        for decision in DECISIONS:
            counts[decision] = 0
        for job_id, side in split.items():
            if side == part:
                label = labels[job_id]
                counts[label] = counts[label] + 1
        print(part, counts)


# A made-up answer in the shape of SCHEMA, so --dry-run can show the reading step too.
SAMPLE_ANSWER = '{"pros": ["Power BI, SQL"], "cons": ["Pest megye, nem Budapest"], "missing": ["iREMS"], "decision": "talán", "score": 5}'


def show_requests(postings: list[dict], args: argparse.Namespace, rubric: str, profile: str, examples: dict[str, str]) -> None:
    """--dry-run: kiírja, mi menne el, API-hívás nélkül (nincs költség, nem tárol semmit).

    Parameters
    ----------
    postings : list[dict]
        A pontozandó hirdetések.
    args : argparse.Namespace
        A parancssori argumentumok (model, effort).
    rubric : str
        A szabályok szövege.
    profile : str
        A profil szövege.
    examples : dict[str, str]
        job_id → RAG-példablokk.
    """
    for posting in postings:
        params = request_params(args.model, args.effort, rubric, profile, posting, examples.get(posting["id"], ""))
        rules_length = len(params["system"][0]["text"])
        profile_length = len(params["system"][1]["text"])
        print(f"\n===== {posting['id']}: {posting['title']}")
        print(f"system: rules {rules_length} characters, profile {profile_length} characters")
        for message in params["messages"]:
            print(f"--- {message['role']} message ---")
            print(message["content"])
    print("\n--- reading a sample answer ---")
    print(parse_verdict(SAMPLE_ANSWER))


def rag_version(version: str, pool: str, embedding: str) -> str:
    """A RAG-futások saját verzióneve, hogy sose írják felül a sima futásokat.

    A sorok kulcsa (job_id, model, prompt_version, effort, run), ezért kell külön név.

    Parameters
    ----------
    version : str
        A prompt verziója, pl. "v5-2d1d54b2".
    pool : str
        "train" vagy "all".
    embedding : str
        "text" vagy "profile".

    Returns
    -------
    str
        Például "v5-2d1d54b2--rag-all-profile".
    """
    version += "--rag"
    if pool == "all":
        version += "-all"
    if embedding == "profile":
        version += "-profile"
    return version


def cmd_score(args: argparse.Namespace) -> None:
    """python scripts/llm_score.py score: pontozza a tanító (vagy teszt) hirdetéseket.

    Parameters
    ----------
    args : argparse.Namespace
        A parancssori argumentumok.
    """
    import anthropic

    load_env()
    split = read_split()

    # The postings of the chosen set (train by default; "all" = every labelled posting).
    ids = []
    for job_id, row in split.items():
        if args.split == "all" or row["split"] == args.split:
            ids.append(job_id)
    ids.sort()
    # A small random sample, e.g. to try a prompt.
    if args.limit:
        sample_size = min(args.limit, len(ids))
        ids = random.Random(args.seed).sample(ids, sample_size)
    # Only this one posting.
    if args.job_id:
        ids = [args.job_id]

    rubric, profile = system_prompt(args.prompt)
    # e.g. "v5-2d1d54b2"
    version = prompt_version(args.prompt, rubric, profile)
    if args.rag:
        version = rag_version(version, args.pool, args.embedding)

    with connect() as conn:
        postings = load_postings(conn, ids)

        # With --rag, every posting gets its own examples block; without it, none.
        examples = {}
        if args.rag:
            import rag

            examples = rag.examples_for_all(conn, postings, split, args.pool, args.embedding)

        print(f"{len(postings)} {args.split} postings, {args.model}, effort {args.effort}, {version}, run {args.run}", flush=True)
        if args.dry_run:
            show_requests(postings, args, rubric, profile, examples)
            return

        # Reads the API key from the environment.
        client = anthropic.Anthropic()
        if args.batch:
            score_batch(client, conn, postings, args.model, args.effort, args.run, rubric, profile, version, examples)
        else:
            score_sync(client, conn, postings, args.model, args.effort, args.run, rubric, profile, version, examples)


# --- The daily run ---------------------------------------------------------------------

# The daily scores get their own version name, like the RAG runs: if a daily posting is
# labelled later, its daily score must not count as an eval run.
DAILY_SUFFIX = "--daily"
DAILY_MODEL = "claude-haiku-5-5"
DAILY_EFFORT = "medium"
DAILY_RUN = 1


def not_yet_scored(ids: list[str], scored_ids: list[str]) -> list[str]:
    """Azok az azonosítók, amelyeknek még nincs napi pontja, ugyanabban a sorrendben.

    Ha az esti átnézés kétszer fut, a második futás semmiért nem fizet.

    Parameters
    ----------
    ids : list[str]
        A nap hirdetései.
    scored_ids : list[str]
        A már pontozottak.

    Returns
    -------
    list[str]
        Például not_yet_scored(["a", "b", "c"], ["b"]) → ["a", "c"].
    """
    todo = []
    for job_id in ids:
        if job_id not in scored_ids:
            todo.append(job_id)
    return todo


def daily_file(day: str, version: str, scores: dict[str, tuple[str, int, list[str]]], ids: list[str], error: str | None = None) -> dict:
    """Az llm_pontok_<nap>.json tartalma, szótárként.

    Parameters
    ----------
    day : str
        A nap, ÉÉÉÉ-HH-NN.
    version : str
        A promptverzió.
    scores : dict[str, tuple[str, int, list[str]]]
        job_id → (döntés, pont, hiányzik) a raw.llm_scores-ból.
    ids : list[str]
        A nap összes hirdetése; a pont nélküliek a "kihagyva" listába kerülnek
        (érvénytelen válasz, vagy a futás előttük leállt).
    error : str | None, optional
        A hiba szövege, ha a futás elakadt, különben None.

    Returns
    -------
    dict
        Például:

            {"datum": "2026-11-14", "prompt": "v5-2d1d54b2--daily", "hiba": None,
             "allasok": [{"id": "3049577", "dontes": "nem", "pont": 3,
                          "hianyzik": ["3-5 év tapasztalat"]}],
             "kihagyva": []}
    """
    postings = []
    skipped = []
    for job_id in ids:
        if job_id in scores:
            decision, score, missing = scores[job_id]
            postings.append({"id": job_id, "dontes": decision, "pont": score, "hianyzik": missing})
        else:
            skipped.append(job_id)
    return {"datum": day, "prompt": version, "hiba": error, "allasok": postings, "kihagyva": skipped}


def cmd_score_new(args: argparse.Namespace) -> None:
    """python scripts/llm_score.py score-new --out MAPPA: pontozza a legújabb nap hirdetéseit.

    Parameters
    ----------
    args : argparse.Namespace
        A parancssori argumentumok (out).
    """
    import anthropic

    load_env()
    rubric, profile = system_prompt(DEFAULT_PROMPT)
    version = prompt_version(DEFAULT_PROMPT, rubric, profile) + DAILY_SUFFIX
    day = ""
    ids = []
    error = None

    with connect() as conn:
        try:
            # Step 1: the newest day's postings (Budapest area or remote).
            rows = conn.execute("select job_id, collected_on from marts.mart_new_postings order by job_id").fetchall()
            for job_id, collected_on in rows:
                ids.append(job_id)
                day = str(collected_on)

            # Step 2: the ones without a daily score yet.
            scored_rows = conn.execute(DAILY_SCORES, (DAILY_MODEL, version, DAILY_EFFORT, DAILY_RUN, ids)).fetchall()
            scored_ids = []
            for row in scored_rows:
                scored_ids.append(row[0])
            todo = not_yet_scored(ids, scored_ids)
            print(f"{day}: {len(ids)} new postings, {len(todo)} to score with {version}", flush=True)

            # Step 3: score them one by one (direct calls: the evening review waits for this).
            if len(todo) > 0:
                client = anthropic.Anthropic()
                postings = load_postings(conn, todo)
                score_sync(client, conn, postings, DAILY_MODEL, DAILY_EFFORT, DAILY_RUN, rubric, profile, version, {})
        # An API or database error: note it, go on.
        except Exception as problem:  # noqa: BLE001
            conn.rollback()
            error = f"{type(problem).__name__}: {problem}"
            print(f"scoring stopped: {error}", file=sys.stderr)

        # Step 4: every daily score of these postings, also the ones from an earlier run.
        scores = {}
        if len(ids) > 0:
            score_rows = conn.execute(DAILY_SCORES, (DAILY_MODEL, version, DAILY_EFFORT, DAILY_RUN, ids)).fetchall()
            for job_id, decision, score, missing in score_rows:
                scores[job_id] = (decision, score, missing)

    # Step 5: the file the evening review reads. Written even after an error, so the
    # review can say in the e-mail that there was no scoring today.
    if day == "":
        day = time.strftime("%Y-%m-%d")
    content = daily_file(day, version, scores, ids, error)
    path = pathlib.Path(args.out) / f"llm_pontok_{day}.json"
    text = json.dumps(content, ensure_ascii=False, indent=1)
    path.write_text(text, encoding="utf-8")
    print(f"wrote {path.name}: {len(content['allasok'])} scored, {len(content['kihagyva'])} skipped")
    if error:
        sys.exit(1)


def main() -> None:
    """Beolvassa a parancssort, és lefuttatja a split, score vagy score-new parancsot."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="cmd", required=True)

    split_command = commands.add_parser("split")
    split_command.add_argument("--seed", type=int, default=42)
    split_command.add_argument("--force", action="store_true")

    score_command = commands.add_parser("score")
    score_command.add_argument("--model", default="claude-haiku-5-5")
    score_command.add_argument("--effort", default="medium", choices=["low", "medium", "high"])
    score_command.add_argument("--prompt", default=DEFAULT_PROMPT, help="file name in prompts/, without .txt")
    score_command.add_argument("--run", type=int, default=1, help="repeat index; keeps earlier runs")
    score_command.add_argument("--split", default="train", choices=["train", "test", "all"])
    score_command.add_argument("--limit", type=int)
    score_command.add_argument("--seed", type=int, default=42)
    score_command.add_argument("--batch", action="store_true", help="Batch API: half price, slower")
    score_command.add_argument("--job-id", help="score only this posting")
    score_command.add_argument("--dry-run", action="store_true", help="print the requests instead of sending them (no cost)")
    score_command.add_argument("--rag", action="store_true", help="show the most similar labelled train postings as examples")
    score_command.add_argument("--pool", default="train", choices=["train", "all"], help="with --rag: examples from the train set only, or from every labelled posting except the one scored (leave-one-out)")
    score_command.add_argument("--embedding", default="text", choices=["text", "profile"], help="with --rag: find the neighbours by the whole text or by the Claude profile (scripts/posting_profile.py)")

    new_command = commands.add_parser("score-new")
    new_command.add_argument("--out", required=True, help="folder of the daily files (allasfigyelo)")

    args = parser.parse_args()
    if args.cmd == "split":
        cmd_split(args)
    elif args.cmd == "score-new":
        cmd_score_new(args)
    else:
        cmd_score(args)


if __name__ == "__main__":
    main()
