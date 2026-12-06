"""Minden hirdetés rövid, Claude által kinyert profilja, az embeddingekhez (RAG).

A teljes hirdetésszöveg embeddingje a témát fogja meg („adatos munka, SQL, BI”), de
Bálint részleteken dönt: szenioritás, évek tapasztalat, nyelv, diákstátusz. Ez a
szkript pont ezeket kéri ki Claude Haikutól, és a features.posting_profiles táblába
menti. Utána a scripts/embed.py --profiles készít embeddinget a profilokból.

    python scripts/posting_profile.py              # új vagy változott hirdetések, Batch API
    python scripts/posting_profile.py --limit 3    # néhány hirdetés, közvetlen hívással, megnézni

Claude csak azt másolhatja ki, ami a hirdetésben áll. Minden listaelemet összevet a
hirdetés szövegével, és ha egy elem szavainak többsége nincs benne, eldobja (és megszámolja).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import sys
import time
from typing import TYPE_CHECKING

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from llm_score import batch_id_for, connect, load_env, message_text

# Only for the type hints: psycopg is not installed in the GitHub test run.
if TYPE_CHECKING:
    from psycopg import Connection

MODEL = "claude-haiku-5-5"
# Copying facts out of a text needs little thinking.
EFFORT = "low"

SENIORITY = ["intern or student", "junior or entry level", "mid level", "senior", "lead or manager", "not stated"]

SCHEMA = {
    "type": "object",
    "properties": {
        "seniority": {"type": "string", "enum": SENIORITY},
        # e.g. "3-5", "" if not stated
        "years_experience": {"type": "string"},
        # e.g. "English advanced"
        "languages": {"type": "array", "items": {"type": "string"}},
        "student_status_required": {"type": "boolean"},
        "requirements": {"type": "array", "items": {"type": "string"}},
        "nice_to_have": {"type": "array", "items": {"type": "string"}},
        "tasks": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["seniority", "years_experience", "languages", "student_status_required", "requirements", "nice_to_have", "tasks"],
    "additionalProperties": False,
}

SYSTEM = """You extract facts from one job posting for a job-matching system.
Copy only what the posting states, in the posting's own words. Do not infer, guess or add anything.

- years_experience: only the number or range, e.g. "3-5", "2+", "0"; "" if not stated.
- languages: each required language with its level as written, e.g. "English fluent", "német C1".
- requirements: the hard must-haves only: tools, technologies, degree, field of experience,
  driving licence. At most 8 items, each at most 6 words. No personality traits or soft skills
  ("pro-active", "team player", "good communication").
- nice_to_have: at most 4 items, each at most 6 words, same kind as requirements.
- tasks: the 3 main tasks, each at most 6 words.
Leave out the company description and the benefits.
If something is not stated: "not stated", an empty string, an empty list or false."""

# The list fields that are checked against the posting text.
LIST_FIELDS = ["languages", "requirements", "nice_to_have", "tasks"]

SAVE = """insert into features.posting_profiles (job_id, model, profile, dropped, text_sha)
           values (%s, %s, %s, %s, %s)
           on conflict (job_id) do update set model = excluded.model, profile = excluded.profile,
               dropped = excluded.dropped, text_sha = excluded.text_sha, created_at = now()"""


def words(text: str) -> list[str]:
    """Egy szöveg azon szavai, amelyek számítanak az ellenőrzésben: kisbetűvel, legalább 4 betűsek.

    Parameters
    ----------
    text : str
        A szöveg.

    Returns
    -------
    list[str]
        Például words("SQL és Python, 3+ év") → ["python"].
    """
    found = []
    for word in re.findall(r"\w+", text.lower()):
        if len(word) >= 4:
            found.append(word)
    return found


def is_in_posting(item: str, posting_text: str) -> bool:
    """Igaz, ha az elem szavainak legalább fele benne van a hirdetés szövegében.

    Egy elem, amelyben egyáltalán nincs hosszú szó (pl. „SQL”), megmarad: nincs mit ellenőrizni.

    Parameters
    ----------
    item : str
        Egy listaelem a profilból.
    posting_text : str
        A hirdetés címe és leírása.

    Returns
    -------
    bool
        Például is_in_posting("Python tapasztalat", "... legalább 2 év Python tapasztalat ...") → True.
    """
    item_words = words(item)
    if len(item_words) == 0:
        return True
    text = posting_text.lower()
    found = 0
    for word in item_words:
        if word in text:
            found = found + 1
    return found * 2 >= len(item_words)


def check_profile(profile: dict, posting_text: str) -> tuple[dict, list[str]]:
    """Eldobja a profil kitalált listaelemeit.

    Parameters
    ----------
    profile : dict
        Claude válasza (SCHEMA szerint).
    posting_text : str
        A hirdetés címe és leírása.

    Returns
    -------
    tuple[dict, list[str]]
        A profil a kitalált elemek nélkül (az eredeti nem változik), és az eldobott elemek.
    """
    checked = dict(profile)
    dropped = []
    for field in LIST_FIELDS:
        kept = []
        for item in profile[field]:
            if is_in_posting(item, posting_text):
                kept.append(item)
            else:
                dropped.append(item)
        checked[field] = kept
    return checked, dropped


def profile_text(title: str, profile: dict) -> str:
    """A profil egyetlen szövegként: ebből készül az embedding.

    Parameters
    ----------
    title : str
        A hirdetés címe.
    profile : dict
        Az ellenőrzött profil.

    Returns
    -------
    str
        Például:

            Title: Senior Financial Analyst
            Seniority: senior | Experience: 3-5 years | Languages: angol felsőfok | Student status: no
            Requirements: SAP; pénzügyi riportolás
            Tasks: controlling riportok
            Nice to have: Power BI
    """
    experience = "not stated"
    if profile["years_experience"]:
        experience = profile["years_experience"] + " years"
    languages = "; ".join(profile["languages"])
    if languages == "":
        languages = "not stated"
    student = "no"
    if profile["student_status_required"]:
        student = "yes"
    lines = [
        f"Title: {title}",
        f"Seniority: {profile['seniority']} | Experience: {experience} | Languages: {languages} | Student status: {student}",
        "Requirements: " + "; ".join(profile["requirements"]),
        "Tasks: " + "; ".join(profile["tasks"]),
        "Nice to have: " + "; ".join(profile["nice_to_have"]),
    ]
    return "\n".join(lines)


def text_sha(title: str, description: str | None) -> str:
    """A hirdetés szövegének rövid ujjlenyomata: ebből látszik, ha a szöveg megváltozott.

    Parameters
    ----------
    title : str
        A hirdetés címe.
    description : str | None
        A hirdetés leírása.

    Returns
    -------
    str
        A sha256 első 16 hexadecimális jegye.
    """
    if description is None:
        description = ""
    text = f"{title}\n\n{description}"
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return digest[:16]


def request_params(title: str, description: str | None) -> dict:
    """Egy hirdetés API-kérésének paraméterei.

    Parameters
    ----------
    title : str
        A hirdetés címe.
    description : str | None
        A hirdetés leírása.

    Returns
    -------
    dict
        A messages.create() argumentumai.
    """
    if description is None:
        description = ""
    message = {"role": "user", "content": f"Title: {title}\n\n{description}"}
    output_format = {"type": "json_schema", "schema": SCHEMA}
    return {
        "model": MODEL,
        "max_tokens": 4000,
        "system": SYSTEM,
        "messages": [message],
        "output_config": {"effort": EFFORT, "format": output_format},
    }


def save(conn: Connection, job_id: str, profile: dict, dropped: int, sha: str) -> None:
    """Elmenti (vagy felülírja) egy hirdetés profilját.

    Parameters
    ----------
    conn : Connection
        Az adatbázis-kapcsolat.
    job_id : str
        A hirdetés azonosítója.
    profile : dict
        Az ellenőrzött profil.
    dropped : int
        Hány elem esett ki az ellenőrzésen.
    sha : str
        A hirdetésszöveg ujjlenyomata (text_sha).
    """
    profile_json = json.dumps(profile, ensure_ascii=False)
    conn.execute(SAVE, (job_id, MODEL, profile_json, dropped, sha))


def store_answer(conn: Connection, posting: tuple[str, str, str | None], message: object) -> list[str] | None:
    """Ellenőriz és elment egy választ.

    Parameters
    ----------
    conn : Connection
        Az adatbázis-kapcsolat.
    posting : tuple[str, str, str | None]
        (job_id, cím, leírás).
    message : object
        Claude válaszüzenete.

    Returns
    -------
    list[str] | None
        Az eldobott elemek, vagy None, ha a válasz nem érvényes JSON.
    """
    job_id, title, description = posting
    try:
        profile = json.loads(message_text(message))
    except (ValueError, KeyError) as error:
        print(f"  {job_id}: invalid answer ({error})", file=sys.stderr)
        return None
    if description is None:
        description = ""
    checked, dropped = check_profile(profile, f"{title}\n{description}")
    save(conn, job_id, checked, len(dropped), text_sha(title, description))
    return dropped


def main() -> None:
    """Profilt készít az új vagy megváltozott hirdetésekhez."""
    import anthropic

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, help="only this many postings, with direct calls")
    args = parser.parse_args()
    load_env()
    client = anthropic.Anthropic()

    with connect() as conn:
        # Step 1: the postings without a profile, or whose text changed since.
        done_rows = conn.execute("select job_id, text_sha from features.posting_profiles").fetchall()
        done = dict(done_rows)
        posting_rows = conn.execute("select id, title, description from raw.job_postings order by id").fetchall()
        todo = []
        for job_id, title, description in posting_rows:
            if done.get(job_id) != text_sha(title, description):
                todo.append((job_id, title, description))
        print(f"{len(todo)} postings to profile", flush=True)

        # Step 2a: a few, one by one, to look at the result.
        if args.limit:
            for posting in todo[: args.limit]:
                params = request_params(posting[1], posting[2])
                message = client.messages.create(**params)
                dropped = store_answer(conn, posting, message)
                conn.commit()
                print(f"  {posting[0]}: dropped {dropped}")
            return

        # Step 2b: all of them in one batch (half price).
        requests = []
        posting_by_request = {}
        for posting in todo:
            request_id = batch_id_for(posting[0])
            params = request_params(posting[1], posting[2])
            requests.append({"custom_id": request_id, "params": params})
            posting_by_request[request_id] = posting
        if len(requests) == 0:
            return
        batch = client.messages.batches.create(requests=requests)
        print(f"batch {batch.id} submitted; polling every 60 s", flush=True)
        while client.messages.batches.retrieve(batch.id).processing_status != "ended":
            time.sleep(60)

        # Step 3: store the answers.
        stored = 0
        dropped_total = 0
        for result in client.messages.batches.results(batch.id):
            posting = posting_by_request[result.custom_id]
            if result.result.type != "succeeded":
                print(f"  {posting[0]}: {result.result.type}", file=sys.stderr)
                continue
            dropped = store_answer(conn, posting, result.result.message)
            if dropped is not None:
                stored = stored + 1
                dropped_total = dropped_total + len(dropped)
        conn.commit()
        print(f"stored {stored} profiles; {dropped_total} items dropped as not in the posting")


if __name__ == "__main__":
    main()
