"""„Keresesi URL-ek” node: összeállítja a profession.hu keresési URL-jeit.

Kulcsszavanként, helyszínszűrőnként és találati oldalanként egy URL:
12 kulcsszó × (3 + 2 + 3 oldal) = 96 URL.

Egy keresési URL így néz ki (középen 32 nulla, itt rövidítve):
    https://www.profession.hu/allasok/2,0,0,python,0,0,...,0,6
                                      |      |              |
                                    oldal kulcsszó    helyszínszűrő
"""

KEYWORDS = [
    "data",
    "analyst",
    # Without accents: 'adatelemzo' falls back to a generic list.
    "elemzo",
    "python",
    "machine-learning",
    "deep-learning",
    "junior",
    "data-scientist",
    "adattudos",
    "scikit-learn",
    # Added 2026-12-05: none of the 29 'ai-engineer' results were in the database yet.
    # 'ai', 'genai' and 'mesterseges-intelligencia' were tried too: mostly sales,
    # marketing and HR postings.
    "ai-engineer",
    "llm",
]
# Multi-word keywords need a HYPHEN (data-analyst). A space (%20 or +) and most
# accented words silently fall back to a generic list: it looks like it works,
# but returns the wrong data. Check that a new keyword really changes the results.

# The last number of the URL filters by work location. Code 0 means "no filter",
# and then the number is left out of the URL completely.
LOCATION_FILTERS = [
    {"code": 6, "label": "Tavmunka/Remote", "pages": 3},
    {"code": 5, "label": "Hibrid/Home office", "pages": 2},
    {"code": 0, "label": "Barmilyen (helyszini is)", "pages": 3},
]

# The search URL has 32 unused positions; profession.hu expects them as zeros.
UNUSED_POSITIONS = ",".join(["0"] * 32)


def build_search_url(page: int, keyword: str, location_code: int) -> str:
    """Összeállít egy keresési URL-t.

    Parameters
    ----------
    page : int
        A találati oldal sorszáma, 1-től.
    keyword : str
        A keresett kulcsszó.
    location_code : int
        A helyszínszűrő kódja; 0 esetén nincs szűrés.

    Returns
    -------
    str
        Például build_search_url(2, "python", 6) → ".../allasok/2,0,0,python,0,...,0,6".
    """
    url = f"https://www.profession.hu/allasok/{page},0,0,{keyword},{UNUSED_POSITIONS}"
    if location_code != 0:
        url = url + "," + str(location_code)
    return url


def main(items: list[dict]) -> list[dict]:
    """Minden kulcsszóra, helyszínszűrőre és oldalra egy keresési elemet készít.

    Parameters
    ----------
    items : list[dict]
        A node bemenete; nem használja, csak az n8n adja át.

    Returns
    -------
    list[dict]
        Keresésenként egy elem: url, keyword, placeLabel és page.
    """
    search_items = []
    for keyword in KEYWORDS:
        for location in LOCATION_FILTERS:
            last_page = location["pages"]
            for page in range(1, last_page + 1):
                url = build_search_url(page, keyword, location["code"])
                search_item = {"url": url, "keyword": keyword, "placeLabel": location["label"], "page": page}
                search_items.append({"json": search_item})
    return search_items
