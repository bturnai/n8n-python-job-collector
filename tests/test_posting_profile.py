"""A Claude-profilok ellenőrzése és szöveggé alakítása (API nélkül)."""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import posting_profile as pp

POSTING = "Elvárások: legalább 2 év Python tapasztalat, angol középfok. Feladatok: riportok készítése."


def test_words_keeps_long_words_only() -> None:
    """Csak a legalább 4 betűs szavak számítanak."""
    assert pp.words("SQL és Python, 3+ év") == ["python"]


def test_item_from_the_posting_is_kept() -> None:
    """A hirdetésben szereplő elem megmarad; hosszú szó nélkül nincs mit ellenőrizni."""
    assert pp.is_in_posting("Python tapasztalat", POSTING)
    assert pp.is_in_posting("SQL", POSTING)


def test_made_up_item_is_dropped() -> None:
    """A kitalált elem kiesik."""
    assert not pp.is_in_posting("Kubernetes és Terraform ismeret", POSTING)


def test_check_profile_counts_dropped_items() -> None:
    """Az ellenőrzés visszaadja az eldobott elemeket, és nem módosítja az eredeti profilt."""
    profile = {
        "seniority": "junior or entry level",
        "years_experience": "2",
        "languages": ["angol középfok"],
        "student_status_required": False,
        "requirements": ["Python tapasztalat", "Kubernetes és Terraform ismeret"],
        "nice_to_have": [],
        "tasks": ["riportok készítése"],
    }
    checked, dropped = pp.check_profile(profile, POSTING)
    assert dropped == ["Kubernetes és Terraform ismeret"]
    assert checked["requirements"] == ["Python tapasztalat"]
    assert profile["requirements"] == ["Python tapasztalat", "Kubernetes és Terraform ismeret"]


def test_profile_text_lines() -> None:
    """A profil szövege soronként egy rész, a megadott sorrendben."""
    profile = {
        "seniority": "senior",
        "years_experience": "3-5",
        "languages": ["angol felsőfok"],
        "student_status_required": False,
        "requirements": ["SAP", "pénzügyi riportolás"],
        "nice_to_have": ["Power BI"],
        "tasks": ["controlling riportok"],
    }
    expected = "Title: Senior Financial Analyst\nSeniority: senior | Experience: 3-5 years | Languages: angol felsőfok | Student status: no\nRequirements: SAP; pénzügyi riportolás\nTasks: controlling riportok\nNice to have: Power BI"
    assert pp.profile_text("Senior Financial Analyst", profile) == expected
