"""A kézi címkézés mintavétele és olvasható oszlopai (adatbázis nélkül)."""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

import make_label_sample as mls


def postings(scores: list[int | None]) -> list[dict]:
    """Kitalált hirdetések a megadott régi pontokkal; az azonosító a sorszám.

    Parameters
    ----------
    scores : list[int | None]
        A régi pontok.

    Returns
    -------
    list[dict]
        Például [{"id": "0", "score": 7}, ...].
    """
    result = []
    for i, score in enumerate(scores):
        result.append({"id": str(i), "score": score})
    return result


def ids_of(sample: list[dict]) -> list[str]:
    """A hirdetések azonosítói, ugyanabban a sorrendben.

    Parameters
    ----------
    sample : list[dict]
        A hirdetések.

    Returns
    -------
    list[str]
        Az azonosítók.
    """
    ids = []
    for posting in sample:
        ids.append(posting["id"])
    return ids


def test_normalize_drops_legal_form_and_case() -> None:
    """A cégforma és a kis-/nagybetű nem számít."""
    assert mls.normalize("MOL Nyrt.") == "mol"
    assert mls.normalize("mol") == "mol"
    assert mls.normalize("TESCO-GLOBAL ZRT.") == "tesco global"


def test_score_bands() -> None:
    """A régi pontok sávjai."""
    bands = []
    for score in (None, 1, 4, 5, 9):
        bands.append(mls.band(score))
    assert bands == ["unscored", "below 5", "below 5", "5+", "5+"]


def test_all_of_a_band_and_quota_of_others() -> None:
    """Az 5+ sávból mind bekerül, a többiből a kvóta."""
    pool = postings([7] * 30 + [2] * 50 + [None] * 50)
    sample = mls.pick_sample(pool, set(), {"5+": None, "below 5": 15, "unscored": 10}, seed=1)
    counts = {}
    for posting in sample:
        name = mls.band(posting["score"])
        counts[name] = counts.get(name, 0) + 1
    assert counts == {"5+": 30, "below 5": 15, "unscored": 10}


def test_must_ids_come_on_top_of_quotas() -> None:
    """A kötelező hirdetések a kvóta fölé jönnek."""
    pool = postings([2] * 50)
    sample = mls.pick_sample(pool, {"3", "40"}, {"below 5": 5}, seed=1)
    sample_ids = ids_of(sample)
    assert "3" in sample_ids
    assert "40" in sample_ids
    assert len(sample) == 7


def test_same_seed_same_sample() -> None:
    """Ugyanaz a seed ugyanazt a mintát adja."""
    pool = postings(list(range(1, 10)) * 10)
    quotas = {"5+": 10, "below 5": 10}
    first = ids_of(mls.pick_sample(pool, set(), quotas, seed=42))
    second = ids_of(mls.pick_sample(pool, set(), quotas, seed=42))
    assert first == second


def test_bullets_split_run_together_hungarian_list() -> None:
    """Egy egybefolyó magyar lista a kisbetű után jövő nagybetűs szavaknál válik szét."""
    text = "Adat töltések fejlesztése Mesterséges intelligencia modellek fejlesztésében részvétel Legalább 2 év tapasztalat Python programozásban."
    assert mls.bullets(text) == [
        "Adat töltések fejlesztése",
        "Mesterséges intelligencia modellek fejlesztésében részvétel",
        "Legalább 2 év tapasztalat Python programozásban.",
    ]


def test_english_and_german_split_only_at_sentence_ends() -> None:
    """Angol és német szövegben csak a mondatvégek választanak el."""
    text = "Wir suchen eine Data Engineerin für Bern. Die Lösung soll Daten synchronisieren."
    assert mls.bullets(text, hungarian=False) == ["Wir suchen eine Data Engineerin für Bern.", "Die Lösung soll Daten synchronisieren."]
    sentence = "The Department of Biomedical Engineering is part of the Faculty of Medicine."
    assert mls.bullets(sentence, hungarian=False) == [sentence]


def test_written_bullets_and_semicolons_always_split() -> None:
    """A munkáltató pontjai és pontosvesszői mindig elválasztanak."""
    assert mls.bullets("• Térinformatika ismerete; • Programozási ismeretek") == ["Térinformatika ismerete", "Programozási ismeretek"]


def test_sections_follow_headings() -> None:
    """A leírás a fejlécei mentén oszlik szakaszokra."""
    parts = mls.split_sections("Állás leírása Feladatok ETL fejlesztése Elvárások SQL tudás Előnyt jelent dbt Amit kínálunk Home office")
    assert parts == {"tasks": "ETL fejlesztése", "requirements": "SQL tudás", "nice": "dbt", "other": "Home office"}


def test_profession_tags() -> None:
    """A profession.hu címkéiből jön az eszköz, a tapasztalat és a nyelv."""
    techs = "Elvárt technológiák SQL PYTHON GIT Biztosított eszközök Laptop Elvárások Angol középfok 1-3 év tapasztalat Főiskola"
    assert mls.tools(techs) == "SQL PYTHON GIT"
    assert mls.experience(techs, "") == "1-3 év tapasztalat"
    assert mls.language(techs, "") == "Angol középfok"


def test_experience_and_seniority_from_text() -> None:
    """A tapasztalat a szövegből, a szint a címből."""
    assert mls.experience(None, "You have at least 3 years of Python") == "at least 3 years (szövegből)"
    assert mls.seniority("Senior Data Engineer") == "senior"
    assert mls.seniority("Data Analyst Intern") == "junior"
    assert mls.seniority("Data Engineer") == ""
