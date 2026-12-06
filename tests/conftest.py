"""Közös pytest-beállítás: a nodes/ mappa importálhatóvá tétele a tesztekben."""

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "nodes"))
