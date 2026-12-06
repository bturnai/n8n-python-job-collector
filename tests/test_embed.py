"""Az embedding bemenő szövege és ujjlenyomata."""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import embed


def test_text_is_title_and_description_with_e5_prefix() -> None:
    """A szöveg a cím és a leírás, az e5-modell "query: " előtagjával."""
    text = embed.embedding_text("Junior Data Analyst", "SQL, Power BI")
    assert text == "query: Junior Data Analyst\n\nSQL, Power BI"


def test_missing_description_keeps_title_only() -> None:
    """Leírás nélkül csak a cím marad."""
    assert embed.embedding_text("Data Engineer", None) == "query: Data Engineer"


def test_changed_text_changes_hash() -> None:
    """Ha a szöveg változik, az ujjlenyomat is; az ujjlenyomat 16 karakter."""
    a = embed.text_sha(embed.embedding_text("Data Analyst", "SQL"))
    b = embed.text_sha(embed.embedding_text("Data Analyst", "SQL, Python"))
    assert a != b
    assert len(a) == 16
