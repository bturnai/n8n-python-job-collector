"""Az LLM-pontozás kiértékelésének mutatói és a Gemini-küszöbök illesztése."""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

from llm_eval import fit_thresholds, majority, metrics, to_decision


def test_metrics_counts_the_costly_miss() -> None:
    """A mutatók megszámolják a drága tévedést: „jelentkeznék” helyett „nem”."""
    pairs = [("jelentkeznék", "jelentkeznék"), ("jelentkeznék", "nem"), ("talán", "talán"), ("nem", "talán")]
    m = metrics(pairs)
    assert m["accuracy"] == 0.5
    assert m["yes_recall"] == 0.5
    assert m["yes_missed"] == 1
    assert m["confusion"][("nem", "talán")] == 1


def test_to_decision_bands() -> None:
    """A pont a két küszöb szerint lesz döntés."""
    decisions = []
    for score in (9, 7, 6, 4, 3):
        decisions.append(to_decision(score, 7, 4))
    assert decisions == ["jelentkeznék", "jelentkeznék", "talán", "talán", "nem"]


def test_fit_thresholds_recovers_clean_bands() -> None:
    """Tiszta sávoknál az illesztett küszöbök minden párt eltalálnak."""
    pairs = [("jelentkeznék", 8), ("jelentkeznék", 9), ("talán", 5), ("talán", 6), ("nem", 2), ("nem", 3)]
    high, low = fit_thresholds(pairs)
    for label, score in pairs:
        assert to_decision(score, high, low) == label


def test_majority_vote_and_hopeful_tie_break() -> None:
    """A többségi szavazat nyer; döntetlennél a reménykeltőbb döntés."""
    assert majority(["nem", "talán", "nem"]) == "nem"
    assert majority(["nem", "talán", "jelentkeznék"]) == "jelentkeznék"
    assert majority(["talán", "nem"]) == "talán"
