"""Összeveti a tárolt LLM-döntéseket és a régi Gemini-pontokat Bálint kézi címkéivel.

    python scripts/llm_eval.py              # tanítóhalmaz
    python scripts/llm_eval.py --split test # csak ha a prompt már végleges

Egy promptverziónak több futása is lehet; az összesítő sor a futások átlagát és
sávját mutatja, hány döntés változik futásonként, és a futások többségi szavazatát.

A Gemini-alapvonalnak csak 1–10-es pontja volt, ezért a három döntés küszöbeit a
tanítóhalmazon illeszti, és a teszthalmazon változatlanul használja.
"""

import argparse
import csv
import os
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
SPLIT_FILE = ROOT / "eval" / "split.csv"
DECISIONS = ["jelentkeznék", "talán", "nem"]
# $ per 1M input / output tokens.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.00, 10.00)}


def metrics(pairs: list[tuple[str, str]]) -> dict:
    """Kiszámolja a tévesztési mátrixot és a fontos mutatókat.

    Parameters
    ----------
    pairs : list[tuple[str, str]]
        (címke, jóslat) párok.

    Returns
    -------
    dict
        n (darabszám), accuracy (egyezés), yes_recall (a „jelentkeznék” címkék közül
        hányat talált el), yes_missed („jelentkeznék” helyett „nem”) és confusion
        ((címke, jóslat) → darab).
    """
    confusion = {}
    for label in DECISIONS:
        for predicted in DECISIONS:
            confusion[(label, predicted)] = 0
    for label, predicted in pairs:
        confusion[(label, predicted)] += 1

    yes_count = 0
    for predicted in DECISIONS:
        yes_count += confusion[("jelentkeznék", predicted)]
    correct = 0
    for decision in DECISIONS:
        correct += confusion[(decision, decision)]

    accuracy = 0.0
    if pairs:
        accuracy = correct / len(pairs)
    yes_recall = 0.0
    if yes_count:
        yes_recall = confusion[("jelentkeznék", "jelentkeznék")] / yes_count
    return {
        "n": len(pairs),
        "accuracy": accuracy,
        "yes_recall": yes_recall,
        "yes_missed": confusion[("jelentkeznék", "nem")],
        "confusion": confusion,
    }


def to_decision(score: int, high: int, low: int) -> str:
    """Egy 1–10-es pontot döntéssé alakít két küszöb alapján.

    Parameters
    ----------
    score : int
        A pont.
    high : int
        Ettől felfelé „jelentkeznék”.
    low : int
        Ettől high-ig „talán”, alatta „nem”.

    Returns
    -------
    str
        A döntés.
    """
    if score >= high:
        return "jelentkeznék"
    if score >= low:
        return "talán"
    return "nem"


def fit_thresholds(pairs: list[tuple[str, int]]) -> tuple[int, int]:
    """Megkeresi a legjobb egyezést adó küszöböket; döntetlennél a nagyobb felidézés nyer.

    Parameters
    ----------
    pairs : list[tuple[str, int]]
        (címke, Gemini-pont) párok.

    Returns
    -------
    tuple[int, int]
        A „jelentkeznék” (high) és a „talán” (low) küszöbe.
    """
    best_key = None
    best_high = None
    best_low = None
    for high in range(2, 11):
        for low in range(1, high + 1):
            decided = []
            for label, score in pairs:
                decision = to_decision(score, high, low)
                decided.append((label, decision))
            result = metrics(decided)
            key = (result["accuracy"], result["yes_recall"])
            if best_key is None or key > best_key:
                best_key = key
                best_high = high
                best_low = low
    return best_high, best_low


def majority(decisions: list[str]) -> str:
    """A leggyakoribb döntés; döntetlennél a reménykeltőbb nyer.

    Egy jó állás kihagyása a drága hiba, ezért nyer döntetlennél a „jelentkeznék” a
    „talán” előtt, és a „talán” a „nem” előtt.

    Parameters
    ----------
    decisions : list[str]
        Egy hirdetés döntései a futásokban.

    Returns
    -------
    str
        A többségi döntés.
    """
    best = None
    best_count = -1
    # DECISIONS is ordered from the most hopeful; ">" keeps the earlier one on a tie.
    for decision in DECISIONS:
        count = decisions.count(decision)
        if count > best_count:
            best = decision
            best_count = count
    return best


def print_block(title: str, result: dict, extra: str = "") -> None:
    """Kiír egy mutatóblokkot a tévesztési mátrixszal.

    Parameters
    ----------
    title : str
        A blokk címe.
    result : dict
        A metrics() eredménye.
    extra : str, optional
        A címsor végére írt kiegészítés.
    """
    print(f"\n{title}  (n={result['n']}){extra}")
    print(f"  egyezés {result['accuracy']:.0%} | jelentkeznék-felidézés {result['yes_recall']:.0%} | jelentkeznék, de 'nem'-nek mondta: {result['yes_missed']}")
    header = ""
    for decision in DECISIONS:
        header += f"{decision:>14}"
    print("  te \\ modell     " + header)
    for label in DECISIONS:
        line = f"  {label:15}"
        for predicted in DECISIONS:
            line += f"{result['confusion'][(label, predicted)]:>14}"
        print(line)


def print_gemini(gemini: dict[str, int], labels: dict[str, str], train: list[tuple[str, str]]) -> None:
    """Kiírja a régi Gemini-pontok eredményét a tanítóhalmazon illesztett küszöbökkel.

    Parameters
    ----------
    gemini : dict[str, int]
        Hirdetés-azonosító → Gemini-pont.
    labels : dict[str, str]
        Hirdetés-azonosító → címke, a kiértékelt halmazban.
    train : list[tuple[str, str]]
        (címke, hirdetés-azonosító) párok a tanítóhalmazból.
    """
    train_pairs = []
    for label, job_id in train:
        if gemini.get(job_id) is not None:
            train_pairs.append((label, gemini[job_id]))
    high, low = fit_thresholds(train_pairs)

    scored = []
    for job_id, label in labels.items():
        if gemini.get(job_id) is not None:
            decision = to_decision(gemini[job_id], high, low)
            scored.append((label, decision))
    unscored = len(labels) - len(scored)
    print_block("Gemini (régi)", metrics(scored), f"; küszöb: {high}+ jelentkeznék, {low}-{high - 1} talán; pontozatlan: {unscored}")


def print_runs(model: str, version: str, effort: str, by_run: dict, labels: dict[str, str]) -> None:
    """Kiírja egy modell–prompt–effort kombináció futásait és az összesítést.

    Parameters
    ----------
    model : str
        A modell neve.
    version : str
        A prompt verziója.
    effort : str
        Az effort szint.
    by_run : dict
        Futás sorszáma → (job_id, döntés, bemeneti token, kimeneti token) lista.
    labels : dict[str, str]
        Hirdetés-azonosító → címke.
    """
    price_in, price_out = PRICES.get(model, (0, 0))
    per_run = []
    for run, rows in by_run.items():
        pairs = []
        tokens_in = 0
        tokens_out = 0
        for job_id, decision, row_in, row_out in rows:
            pairs.append((labels[job_id], decision))
            tokens_in += row_in
            tokens_out += row_out
        result = metrics(pairs)
        cost = (tokens_in * price_in + tokens_out * price_out) / 1e6
        print_block(f"{model} {version} {effort} futás {run}", result, f"; {tokens_in} + {tokens_out} token, listaáron ${cost:.3f} (batch: fele)")
        per_run.append(result)
    if len(by_run) < 2:
        return

    votes = {}
    for rows in by_run.values():
        for job_id, decision, _, _ in rows:
            votes.setdefault(job_id, []).append(decision)
    # Only postings scored in every run.
    complete = {}
    for job_id, job_votes in votes.items():
        if len(job_votes) == len(by_run):
            complete[job_id] = job_votes
    flipping = 0
    for job_votes in complete.values():
        if len(set(job_votes)) > 1:
            flipping += 1

    accuracies = []
    recalls = []
    for result in per_run:
        accuracies.append(result["accuracy"])
        recalls.append(result["yes_recall"])
    mean_accuracy = sum(accuracies) / len(accuracies)
    mean_recall = sum(recalls) / len(recalls)
    print(f"\n== {model} {version} {effort}: {len(by_run)} futás ==")
    print(f"  egyezés átlag {mean_accuracy:.0%} (sáv {min(accuracies):.0%}-{max(accuracies):.0%}) | felidézés átlag {mean_recall:.0%} (sáv {min(recalls):.0%}-{max(recalls):.0%})")
    print(f"  futásonként változó döntés: {flipping} / {len(complete)} hirdetés")

    majority_pairs = []
    for job_id, job_votes in complete.items():
        majority_pairs.append((labels[job_id], majority(job_votes)))
    print_block(f"{model} {version} {effort} többségi szavazat", metrics(majority_pairs))


def main() -> None:
    """Beolvassa a címkéket és a tárolt döntéseket, és kiírja az összevetést."""
    # Imported here, not at the top: the GitHub test run installs only pytest,
    # and the tests import this file.
    import psycopg

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--split", default="train", choices=["train", "test", "all"])
    args = parser.parse_args()

    split = {}
    with open(SPLIT_FILE, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            split[row["job_id"]] = row
    labels = {}
    train = []
    for job_id, row in split.items():
        if args.split == "all" or row["split"] == args.split:
            labels[job_id] = row["label"]
        if row["split"] == "train":
            train.append((row["label"], job_id))

    database_url = os.environ.get("DATABASE_URL", "dbname=jobs")
    with psycopg.connect(database_url) as conn:
        gemini_rows = conn.execute("select id, (payload->>'score')::int from raw.job_postings where payload ? 'score'").fetchall()
        runs = conn.execute(
            """select model, prompt_version, effort, run, job_id, decision, input_tokens, output_tokens
               from raw.llm_scores where job_id = any(%s)
               order by model, prompt_version, effort, run""",
            (list(labels),),
        ).fetchall()
    gemini = {}
    for job_id, score in gemini_rows:
        gemini[job_id] = score

    print_gemini(gemini, labels, train)

    grouped = {}
    for model, version, effort, run, job_id, decision, tokens_in, tokens_out in runs:
        group = grouped.setdefault((model, version, effort), {})
        group.setdefault(run, []).append((job_id, decision, tokens_in or 0, tokens_out or 0))
    for (model, version, effort), by_run in grouped.items():
        print_runs(model, version, effort, by_run, labels)


if __name__ == "__main__":
    main()
