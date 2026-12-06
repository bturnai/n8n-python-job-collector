"""A mart relevanciaszabályának Python-másolata (adatbázis nélkül)."""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

from compare_mart_json import is_relevant


def test_remote_anywhere_is_relevant() -> None:
    """A távmunka bárhol releváns."""
    assert is_relevant({"placeLabel": "Tavmunka/Remote", "location": "Lausanne"})


def test_budapest_area_is_relevant_in_any_work_mode() -> None:
    """A budapesti agglomeráció minden munkarendben releváns."""
    assert is_relevant({"placeLabel": "Barmilyen (helyszini is)", "location": "Pest megye, Budapest"})
    assert is_relevant({"placeLabel": "Hibrid/Home office", "location": "Pest megye"})


def test_hybrid_abroad_is_not_relevant() -> None:
    """A külföldi hibrid munka nem releváns."""
    assert not is_relevant({"placeLabel": "Hibrid/Home office", "location": "Svájc"})


def test_missing_location_is_not_budapest() -> None:
    """A hiányzó helyszín nem számít budapestinek."""
    assert not is_relevant({"placeLabel": "Barmilyen (helyszini is)", "location": None})
