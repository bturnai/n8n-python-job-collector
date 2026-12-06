"""Egy nagy fixture-fájl kicsi, olvasható változatát írja meg.

A valódi fixture-ök több tíz megabájtosak (főleg letöltött HTML), szerkesztőben
megnyithatatlanok. A váz megtartja a szerkezetet, de rövidíti a tartalmat: a hosszú
szövegek STRING_LIMIT karakterre vágódnak, a listákból csak az első LIST_LIMIT elem
marad, egy megjegyzéssel, hogy hány volt összesen.

Használat: python scripts/fixture_skeleton.py tests/fixtures/real/<név>.json
           -> mellé írja: tests/fixtures/real/<név>_vaz.json
"""

import json
import pathlib
import sys

STRING_LIMIT = 120
LIST_LIMIT = 2


def shorten(value: object) -> object:
    """Rövidíti az értéket: a hosszú szövegeket és listákat, a szótárakban is.

    Parameters
    ----------
    value : object
        Bármilyen JSON-érték.

    Returns
    -------
    object
        A rövidített érték; a számok és a logikai értékek változatlanok.
    """
    if isinstance(value, str):
        if len(value) <= STRING_LIMIT:
            return value
        return value[:STRING_LIMIT] + f"... [{len(value)} karakter]"
    if isinstance(value, list):
        short = []
        for element in value[:LIST_LIMIT]:
            short.append(shorten(element))
        if len(value) > LIST_LIMIT:
            short.append(f"... [osszesen {len(value)} elem]")
        return short
    if isinstance(value, dict):
        result = {}
        for key, element in value.items():
            result[key] = shorten(element)
        return result
    return value


def main(path: str) -> None:
    """Megírja a fixture vázát a fájl mellé, és kiírja a méretét.

    Parameters
    ----------
    path : str
        A fixture-fájl elérési útja.
    """
    source = pathlib.Path(path)
    target = source.with_name(source.stem + "_vaz.json")
    text = source.read_text()
    data = json.loads(text)
    short_data = shorten(data)
    target.write_text(json.dumps(short_data, ensure_ascii=False, indent=2))
    size_kb = target.stat().st_size // 1024
    print(f"{target} ({size_kb} KB)")


if __name__ == "__main__":
    main(sys.argv[1])
