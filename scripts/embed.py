"""Hirdetések beágyazása helyi, többnyelvű modellel, és a hasonlók keresése (pgvector).

    python scripts/embed.py embed                        # új vagy változott hirdetések
    python scripts/embed.py embed --profiles             # a Claude-profilok beágyazása
    python scripts/embed.py neighbors <job_id> --k 5     # a leghasonlóbb címkézett
                                                         # tanítóhirdetések

A beágyazott szöveg a cím és a leírás, a cég neve nélkül.
"""

from __future__ import annotations

import argparse
import hashlib
import pathlib
import sys
from typing import TYPE_CHECKING

# Run as a script, Python does not look for modules next to this file,
# so the folder is added.
SCRIPTS_FOLDER = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_FOLDER))
from llm_score import connect, read_split
from posting_profile import profile_text

# Only for the type hints: psycopg is not installed in the GitHub test run.
if TYPE_CHECKING:
    from psycopg import Connection

MODEL = "intfloat/multilingual-e5-small"
MAX_TOKENS = 512
# e5 models were trained with a prefix; "query: " on both sides is the one for comparing
# texts of the same kind (posting with posting), "passage: " is for documents searched
# by a question.
PREFIX = "query: "
# The embeddings of the Claude profiles (scripts/posting_profile.py) are stored next to
# the full-text ones, under this name in the model column.
PROFILE_KEY = MODEL + ":profile"


def embedding_text(title: str, description: str | None) -> str:
    """Összeállítja a beágyazandó szöveget egy hirdetésből.

    Parameters
    ----------
    title : str
        A hirdetés címe.
    description : str | None
        A hirdetés leírása. Ha None, csak a cím kerül a szövegbe.

    Returns
    -------
    str
        Az e5-előtag, a cím, egy üres sor és a leírás, a végéről levágott szóközökkel.
        Például: "query: Data Engineer\\n\\nSQL, Python".
    """
    if description is None:
        description = ""
    text = f"{PREFIX}{title}\n\n{description}"
    return text.strip()


def text_sha(text: str) -> str:
    """Rövid ujjlenyomatot készít egy szövegből.

    Parameters
    ----------
    text : str
        A beágyazandó szöveg.

    Returns
    -------
    str
        A szöveg SHA-256 hashének első 16 hexadecimális karaktere.
    """
    text_bytes = text.encode("utf-8")
    full_hash = hashlib.sha256(text_bytes).hexdigest()
    return full_hash[:16]


def texts_to_embed(conn: Connection, profiles: bool) -> list[tuple[str, str]]:
    """Kiolvassa az adatbázisból minden hirdetés beágyazandó szövegét.

    Parameters
    ----------
    conn : Connection
        Nyitott kapcsolat a jobs adatbázishoz.
    profiles : bool
        Ha True, a Claude-profilok szövegét adja, különben a címet és a leírást.

    Returns
    -------
    list[tuple[str, str]]
        (job_id, szöveg) párok, hirdetésenként egy.
    """
    texts = []
    if profiles:
        rows = conn.execute("""
                            select
                                p.job_id,
                                j.title,
                                p.profile
                            from
                                features.posting_profiles p
                            join
                                raw.job_postings j
                            on 
                                j.id = p.job_id
                            """).fetchall()
        for job_id, title, profile in rows:
            text = PREFIX + profile_text(title, profile)
            texts.append((job_id, text))
    else:
        rows = conn.execute("""
                            select
                                id,
                                title,
                                description
                            from
                                raw.job_postings
                            """).fetchall()
        for job_id, title, description in rows:
            text = embedding_text(title, description)
            texts.append((job_id, text))
    return texts


def cmd_embed(args: argparse.Namespace) -> None:
    """Beágyazza az új vagy változott szövegeket, és elmenti a vektorokat.

    Parameters
    ----------
    args : argparse.Namespace
        A parancssori argumentumok; a profiles mező dönti el, hogy a teljes szöveget
        vagy a Claude-profilokat ágyazza be.
    """
    # Imported here, not at the top: the GitHub test run installs only pytest,
    # and the tests import this file.
    from pgvector.psycopg import register_vector
    from sentence_transformers import SentenceTransformer

    if args.profiles:
        key = PROFILE_KEY
    else:
        key = MODEL

    with connect() as conn:
        register_vector(conn)
        rows = texts_to_embed(conn, args.profiles)

        # Only new or changed texts are embedded again: the stored hash shows
        # which text each saved vector was made from.
        stored = conn.execute(
            """
            select
                job_id,
                text_sha
            from
                features.job_embeddings
            where
                model = %s
            """, (key,)).fetchall()
        done = {}
        for job_id, sha in stored:
            done[job_id] = sha

        todo = []
        for job_id, text in rows:
            new_sha = text_sha(text)
            if done.get(job_id) != new_sha:
                todo.append((job_id, text))

        text_count = len(rows)
        todo_count = len(todo)
        print(f"{text_count} texts, {todo_count} to embed as {key}", flush=True)
        if todo_count == 0:
            return

        texts = []
        for job_id, text in todo:
            texts.append(text)

        model = SentenceTransformer(MODEL)
        # The model reads only the first MAX_TOKENS tokens; the token counts show
        # which texts it could not read to the end.
        tokenized = model.tokenizer(texts)
        lengths = []
        for token_ids in tokenized["input_ids"]:
            lengths.append(len(token_ids))
        vectors = model.encode(texts, batch_size=16, normalize_embeddings=True, show_progress_bar=True)

        for i in range(todo_count):
            job_id, text = todo[i]
            sha = text_sha(text)
            truncated = lengths[i] > MAX_TOKENS
            conn.execute(
                """
                insert into
                    features.job_embeddings
                    (
                        job_id,
                        model,
                        embedding,
                        text_sha,
                        truncated)
                values (%s, %s, %s, %s, %s)
                on conflict
                    (job_id, model) do update set embedding = excluded.embedding,
                    text_sha = excluded.text_sha, truncated = excluded.truncated, embedded_at = now()""",
                (job_id, key, vectors[i], sha, truncated))
        conn.commit()

        truncated_count = 0
        for n_tokens in lengths:
            if n_tokens > MAX_TOKENS:
                truncated_count += 1
        print(f"stored {todo_count}; {truncated_count} longer than {MAX_TOKENS} tokens (the model reads the start only)")


def nearest(conn: Connection, job_id: str, candidates: list[str], k: int, key: str = MODEL) -> list[tuple[str, float]]:
    """Megkeresi a jelöltek közül a k leghasonlóbbat egy hirdetéshez.

    Parameters
    ----------
    conn : Connection
        Nyitott kapcsolat a jobs adatbázishoz.
    job_id : str
        A hirdetés, amelyhez a hasonlókat keresi. Saját magát sosem adja vissza.
    candidates : list[str]
        A hirdetések, amelyek közül választhat.
    k : int
        Legfeljebb ennyi hirdetést ad vissza.
    key : str, optional
        Melyik beágyazásokat hasonlítja: MODEL (teljes szöveg, alapértelmezett)
        vagy PROFILE_KEY (Claude-profilok).

    Returns
    -------
    list[tuple[str, float]]
        (job_id, hasonlóság) párok, a leghasonlóbbal kezdve. A hasonlóság
        1 mínusz a koszinusztávolság.
    """
    return conn.execute(
        """
        select
            e.job_id,
            -- <=> is the cosine distance in pgvector; 1 - distance is the similarity
            1 - (e.embedding <=> q.embedding) as similarity
        from
            features.job_embeddings e
        join
            features.job_embeddings q
        on
            q.job_id = %s and q.model = e.model
        where
            e.model = %s and
            e.job_id = any(%s)
            and e.job_id <> %s
        order by
            e.embedding <=> q.embedding
        limit
            %s
        """,
        (job_id, key, candidates, job_id, k)).fetchall()


def cmd_neighbors(args: argparse.Namespace) -> None:
    """Kiírja egy hirdetés leghasonlóbb címkézett tanítóhirdetéseit.

    Parameters
    ----------
    args : argparse.Namespace
        A parancssori argumentumok: job_id (a vizsgált hirdetés) és k (hány
        szomszédot írjon ki).
    """
    split = read_split()
    train = []
    for job_id, row in split.items():
        if row["split"] == "train":
            train.append(job_id)

    with connect() as conn:
        rows = conn.execute("""
                            select
                                id,
                                title
                            from
                                raw.job_postings
                            """).fetchall()
        titles = {}
        for job_id, title in rows:
            titles[job_id] = title

        own = split.get(args.job_id)
        if own:
            note = f"  [your label: {own['label']}, {own['split']}]"
        else:
            note = "  [not labelled]"
        print(f"{args.job_id}: {titles[args.job_id]}{note}")

        neighbours = nearest(conn, args.job_id, train, args.k)
        for job_id, similarity in neighbours:
            label = split[job_id]["label"]
            print(f"  {similarity:.3f}  {label:<13} {titles[job_id]}")


def main() -> None:
    """Beolvassa a parancssort, és lefuttatja a kért parancsot (embed vagy neighbors)."""
    first_doc_line = __doc__.splitlines()[0]
    parser = argparse.ArgumentParser(description=first_doc_line)
    commands = parser.add_subparsers(dest="cmd", required=True)

    embed_parser = commands.add_parser("embed")
    embed_parser.add_argument("--profiles", action="store_true", help="embed the Claude profiles")

    neighbors_parser = commands.add_parser("neighbors")
    neighbors_parser.add_argument("job_id")
    neighbors_parser.add_argument("--k", type=int, default=5)

    args = parser.parse_args()
    if args.cmd == "embed":
        cmd_embed(args)
    elif args.cmd == "neighbors":
        cmd_neighbors(args)


if __name__ == "__main__":
    main()
