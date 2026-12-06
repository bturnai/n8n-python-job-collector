"""Kisorsolja a kézi címkézés mintáját az LLM-pontozás kiértékeléséhez, és Excelbe írja.

A címkék Bálint saját döntései (jelentkeznék / talán / nem), így a kiértékelés őt méri
a pontozóhoz, nem egy másik modellt. A mintában benne van minden hirdetés, amit a régi
Gemini-előpontozás 5-re vagy többre értékelt; véletlen ellenőrzés az alacsonyabbra
értékeltekből (hogy látsszon, milyen jó hirdetést dobott volna el); véletlen válogatás
a 2026-10-16 óta pontozatlan hirdetésekből; és mindig azok, amelyeket az esti átnézés
elküldött e-mailben, vagy amelyekre jelentkezett. A régi pontok nem látszanak a
táblában, így nem befolyásolhatják a címkéket.

A tábla gyors olvasásra készül: a szint, a tapasztalat, a nyelv és az eszközök külön
oszlopot kapnak, az egysoros leírás pedig saját fejlécek alatti pontokra bomlik
(feladatok, elvárások, előny). Mindez szándékosan szabályalapú: egy modell által írt
összefoglaló egy modell olvasatát vinné bele a címkékbe, amelyekhez később a modellt mérjük.

Használat:
  python scripts/make_label_sample.py OUT.xlsx [--seed 42]
"""

import argparse
import json
import os
import pathlib
import random
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA_DIR = ROOT.parent / "allasfigyelo"
APPLICATION_LOG = ROOT.parent / "dokumentumok" / "Allaskeresesi_naplo.xlsx"

LABELS = ["jelentkeznék", "talán", "nem"]
# How many postings each old score band gives; None = all of them.
QUOTAS = {"5+": None, "below 5": 15, "unscored": 10}

UPPER = "A-ZÁÉÍÓÖŐÚÜŰ"
LOWER = "a-záéíóöőúüűäß"
COMPANY_SUFFIX = re.compile(r"\b(kft|zrt|nyrt|bt|ltd|gmbh|ag|inc|llc)\b\.?")

# Heading in the description -> the column its bullets go to.
SECTIONS = {
    "tasks": r"Feladatok|What you(?:'|’)ll do|What you will do|Your role|The role|Key responsibilities|Your responsibilities|Responsibilities|Your tasks|Tasks|Deine Aufgaben|Ihre Aufgaben",
    "requirements": r"Elvárások|Feltételek|What you bring|Requirements|Qualifications|Your profile|Who you are|What we(?:'|’)re looking for|Must[- ]have|Dein Profil|Ihr Profil",
    "nice": r"Előnyt jelent|Előny|Nice[- ]to[- ]have|Bonus",
    "other": r"Amit kínálunk|Ajánlatunk|What we offer|Benefits|Wir bieten|About the role|Állás leírása",
}


def section_heading_pattern() -> re.Pattern:
    """Egy regex, amely bármelyik fejlécet megtalálja, és a csoport neve megmondja, melyik oszlopé.

    Returns
    -------
    re.Pattern
        Például a „Feladatok:” találat csoportneve "tasks".
    """
    alternatives = []
    for name, pattern in SECTIONS.items():
        alternatives.append(f"(?P<{name}>\\b(?:{pattern}))\\b:?")
    return re.compile("|".join(alternatives))


SECTION_HEADING = section_heading_pattern()

# Capitalised words that are names inside a sentence, not the start of a new item.
NAMES = {
    "Python", "Git", "Docker", "Linux", "Excel", "Power", "Tableau", "Java", "Azure",
    "Google", "Microsoft", "Spark", "Databricks", "Snowflake", "Kubernetes", "Airflow",
    "Kafka", "Pandas", "Polars", "Scala", "Oracle", "Jira", "Confluence", "Office",
    "Cloud", "Platform", "Budapest", "Magyarország", "Hungary", "Europe", "European",
    "Apache", "Iceberg", "Business", "Intelligence", "Data", "Machine", "Learning",
    "Science", "Looker", "Qlik", "Synapse", "Fabric", "Hugging", "Face", "Named", "Entity",
    "TensorFlow", "PyTorch", "Keras", "Transformerek", "Flask", "FastAPI", "Django",
}
SENIORITY = [
    ("senior", r"\bsenior\b|\blead\b|\bprincipal\b|\bstaff\b|\bhead of\b|vezető"),
    ("junior", r"\bjunior\b|\bjr\b|gyakornok|\bintern|trainee|pályakezdő|graduate"),
    ("medior", r"\bmedior\b|\bmid\b"),
]

# Column header and width in the sheet.
COLUMNS = [
    ("döntés", 14), ("megjegyzés", 26), ("cím", 30), ("cég", 22), ("helyszín", 18),
    ("munkarend", 16), ("szint", 9), ("tapasztalat", 16), ("nyelv", 18), ("eszközök", 26),
    ("feladatok", 55), ("elvárások", 55), ("előny", 40), ("egyéb szöveg", 45),
    ("link", 24), ("job_id", 12), ("gyűjtve", 11),
]


def normalize(text: str | None) -> str:
    """Kisbetűs szöveg, cégforma és írásjelek nélkül.

    Parameters
    ----------
    text : str | None
        Egy cég- vagy pozíciónév.

    Returns
    -------
    str
        Például normalize("MOL Nyrt.") → "mol".
    """
    if text is None:
        text = ""
    text = COMPANY_SUFFIX.sub("", text.lower())
    text = re.sub(r"[^\w]+", " ", text)
    return text.strip()


def band(score: int | None) -> str:
    """A régi Gemini-pont sávja; a 2026-10-16 óta gyűjtött hirdetéseknek nincs pontja.

    Parameters
    ----------
    score : int | None
        A régi pont.

    Returns
    -------
    str
        "5+", "below 5" vagy "unscored".
    """
    if score is None:
        return "unscored"
    if score >= 5:
        return "5+"
    return "below 5"


def pick_sample(postings: list[dict], must_ids: set[str], quotas: dict[str, int | None], seed: int) -> list[dict]:
    """Kisorsolja a mintát.

    Előbb a must_ids hirdetései kerülnek be, utána sávonként a kvóta (None = mind),
    véletlenszerűen; a végén az egész össze van keverve.

    Parameters
    ----------
    postings : list[dict]
        Az összes hirdetés.
    must_ids : set[str]
        Mindenképp bekerülő hirdetések (elküldött, jelentkezett).
    quotas : dict[str, int | None]
        Sáv → hány hirdetés jön belőle.
    seed : int
        A véletlengenerátor kezdőértéke: ugyanazzal a seeddel ugyanaz a minta.

    Returns
    -------
    list[dict]
        A minta, összekeverve.
    """
    rng = random.Random(seed)
    chosen = []
    for posting in postings:
        if posting["id"] in must_ids:
            chosen.append(posting)
    for name, quota in quotas.items():
        group = []
        for posting in postings:
            if band(posting["score"]) == name and posting["id"] not in must_ids:
                group.append(posting)
        rng.shuffle(group)
        if quota is None:
            chosen.extend(group)
        else:
            chosen.extend(group[:quota])
    rng.shuffle(chosen)
    return chosen


def is_german(text: str | None) -> bool:
    """Igaz, ha a szöveg németnek látszik (legalább 5 gyakori német szó).

    Parameters
    ----------
    text : str | None
        A hirdetés leírása.

    Returns
    -------
    bool
        Német-e.
    """
    if text is None:
        text = ""
    german_words = re.findall(r"\b(und|wir|die|der|für|mit|Sie)\b", text)
    return len(german_words) >= 5


def is_hungarian(text: str | None) -> bool:
    """Igaz, ha a szöveg se nem angol, se nem német.

    Az angol és a német hirdetések lezárják a mondataikat; a magyar listák gyakran nem.

    Parameters
    ----------
    text : str | None
        A hirdetés leírása.

    Returns
    -------
    bool
        Magyar-e.
    """
    if text is None:
        text = ""
    english_words = re.findall(r"\b(the|and|you|with|of|to)\b", text)
    english = len(english_words) >= 5
    return not english and not is_german(text)


def _is_name(word: str) -> bool:
    """Igaz, ha a szó név (nem új listaelem eleje): rövid, két nagybetűs, vagy a NAMES-ben van.

    Parameters
    ----------
    word : str
        Egy szó a szövegből.

    Returns
    -------
    bool
        Például _is_name("Python") → True, _is_name("SQL") → True, _is_name("Feladatok") → False.
    """
    core = word.strip(".,;:()/")
    if len(core) < 2:
        return True
    two_capitals = re.search(f"[{UPPER}].*[{UPPER}]", core)
    if two_capitals is not None:
        return True
    return core in NAMES


def bullets(text: str, hungarian: bool = True) -> list[str]:
    """Egy egybefolyó listát elemekre vág.

    A munkáltató által írt pontok és pontosvesszők mindig új elemet kezdenek. Ezen
    túl a gyűjtő szóközzel fűzte össze a listaelemeket, így egy magyar listában az új
    elem úgy látszik, hogy egy kisbetűs szó után nagybetűs jön ("...fejlesztése
    Mesterséges..."). Az angol és a német hirdetések lezárják a mondataikat (és a német
    minden főnevet nagybetűvel ír), ezért ott csak a mondatvég számít.

    Parameters
    ----------
    text : str
        A szakasz szövege.
    hungarian : bool, optional
        Magyar-e a szöveg.

    Returns
    -------
    list[str]
        A listaelemek.
    """
    items = []
    for piece in re.split(r"\s*[•;]\s*", text):
        if piece.strip():
            items.extend(_split_piece(piece, hungarian))
    return items


def _split_piece(text: str, hungarian: bool) -> list[str]:
    """Egy pont vagy pontosvessző nélküli darabot vág elemekre (lásd bullets()).

    Parameters
    ----------
    text : str
        A darab szövege.
    hungarian : bool
        Magyar-e a szöveg.

    Returns
    -------
    list[str]
        A listaelemek.
    """
    words = text.split()
    items = []
    current = []
    for i, word in enumerate(words):
        prev = ""
        if i > 0:
            prev = words[i - 1]
        capital = re.match(f"[{UPPER}]", word) is not None
        new_item = capital and prev.endswith((".", "!", "?", ":"))

        prev_capital = re.match(f"[{UPPER}]", prev) is not None
        can_split_here = capital and hungarian and prev != ""
        neither_is_name = not _is_name(word) and not _is_name(prev)
        if can_split_here and neither_is_name and not prev_capital:
            prev_ends_lower = re.search(f"[{LOWER}0-9)]$", prev) is not None
            new_item = new_item or prev_ends_lower

        if new_item and current:
            items.append(" ".join(current))
            current = []
        current.append(word)
    if current:
        items.append(" ".join(current))

    # A guessed one- or two-word piece is almost always a broken name.
    merged = []
    for item in items:
        if merged and len(item.split()) < 3:
            merged[-1] += " " + item
        else:
            merged.append(item)
    return merged


def split_sections(text: str | None) -> dict[str, str]:
    """A leírást a fejlécei mentén oszlopokra bontja; a fejléc előtti szöveg az 'other'.

    Parameters
    ----------
    text : str | None
        A hirdetés leírása.

    Returns
    -------
    dict[str, str]
        Oszlop → szöveg, csak a nem üresek.
    """
    if text is None:
        text = ""
    parts = {}
    column = "other"
    start = 0
    for match in SECTION_HEADING.finditer(text):
        parts[column] = parts.get(column, "") + " " + text[start : match.start()]
        column = match.lastgroup
        start = match.end()
    parts[column] = parts.get(column, "") + " " + text[start:]

    sections = {}
    for name, body in parts.items():
        if body.strip():
            sections[name] = body.strip()
    return sections


def as_bullets(text: str | None, hungarian: bool) -> str:
    """Egy szakasz pontokba szedve, soronként egy „• elem”.

    Parameters
    ----------
    text : str | None
        A szakasz szövege.
    hungarian : bool
        Magyar-e a szöveg.

    Returns
    -------
    str
        A pontok; üres szakasznál "".
    """
    if not text:
        return ""
    lines = []
    for item in bullets(text, hungarian):
        lines.append("• " + item)
    return "\n".join(lines)


def tools(techs: str | None) -> str:
    """Az elvárt eszközök: profession.hu-n az 'Elvárt technológiák' lista, más forrásnál a címkelista.

    Parameters
    ----------
    techs : str | None
        A hirdetés techs mezője.

    Returns
    -------
    str
        Az eszközök, vagy "".
    """
    if not techs:
        return ""
    match = re.match(r"Elvárt technológiák (.*?) (?:Biztosított eszközök|Elvárások)", techs)
    if match:
        return match.group(1)
    # A profession.hu tag list without a tools part.
    if "Elvárások" in techs:
        return ""
    return techs


def experience(techs: str | None, text: str | None) -> str:
    """Az elvárt tapasztalat: a profession.hu-címkéből, vagy ha ott nincs, a leírásból.

    Parameters
    ----------
    techs : str | None
        A hirdetés techs mezője.
    text : str | None
        A hirdetés leírása.

    Returns
    -------
    str
        Például "1-3 év tapasztalat" vagy "at least 3 years (szövegből)", vagy "".
    """
    if techs is None:
        techs = ""
    if text is None:
        text = ""
    match = re.search(r"\d+-\d+ év tapasztalat|Nem kell tapasztalat|\d+ év (?:feletti|alatti) tapasztalat", techs)
    if match:
        return match.group(0)
    match = re.search(r"(?:legalább |at least |min(?:imum)?\.? )?\d+\+?(?:\s*-\s*\d+)?\s*(?:év|years?|Jahre)", text, re.IGNORECASE)
    if match:
        return f"{match.group(0)} (szövegből)"
    return ""


def language(techs: str | None, text: str | None) -> str:
    """Az elvárt nyelvek a profession.hu-címkéből, plusz egy jelzés, ha a hirdetés németes.

    Parameters
    ----------
    techs : str | None
        A hirdetés techs mezője.
    text : str | None
        A hirdetés leírása.

    Returns
    -------
    str
        Például "Angol középfok, német említve", vagy "".
    """
    requirements = ""
    if techs and "Elvárások" in techs:
        requirements = techs.split("Elvárások")[-1]
    tags = re.findall(r"(?:Angol|Német|Magyar) \w+", requirements)
    # Each language once, in the order of the tags.
    found = []
    for tag in tags:
        if tag not in found:
            found.append(tag)

    if text is None:
        text = ""
    if is_german(text):
        found.append("a hirdetés németül")
    elif re.search(r"\b(német|German|Deutsch)\b", text):
        found.append("német említve")
    return ", ".join(found)


def seniority(title: str | None) -> str:
    """A szint a címből: "senior", "junior", "medior" vagy "".

    Parameters
    ----------
    title : str | None
        A hirdetés címe.

    Returns
    -------
    str
        Az első illeszkedő szint, vagy "".
    """
    if title is None:
        title = ""
    for level, pattern in SENIORITY:
        if re.search(pattern, title, re.IGNORECASE):
            return level
    return ""


def emailed_ids() -> set[str]:
    """Az esti átnézés által e-mailben elküldött hirdetések azonosítói.

    Returns
    -------
    set[str]
        A job_id-k az elkuldve.json-ból.
    """
    text = (DATA_DIR / "elkuldve.json").read_text(encoding="utf-8")
    sent = json.loads(text)
    ids = set()
    for item in sent["elkuldott_allasok"]:
        ids.add(str(item["id"]))
    return ids


def applied_ids(postings: list[dict]) -> set[str]:
    """Azok a hirdetések, amelyek cége és címe egyezik a jelentkezési napló egy sorával.

    Parameters
    ----------
    postings : list[dict]
        Az összes hirdetés.

    Returns
    -------
    set[str]
        A job_id-k.
    """
    import openpyxl

    workbook = openpyxl.load_workbook(APPLICATION_LOG, read_only=True)
    sheet = workbook["Munka1"]
    applied = set()
    for row in sheet.iter_rows(min_row=3, values_only=True):
        if row[1] and row[2]:
            applied.add((normalize(row[2]), normalize(row[1])))

    ids = set()
    for posting in postings:
        key = (normalize(posting["company"]), normalize(posting["title"]))
        if key in applied:
            ids.add(posting["id"])
    return ids


def load_postings() -> list[dict]:
    """Beolvassa az összes hirdetést az adatbázisból.

    Returns
    -------
    list[dict]
        Hirdetésenként egy szótár; a score a régi Gemini-pont (vagy None).
    """
    import psycopg

    query = """select id, collected_on, source, title, company, location, place_label,
                      url, techs, description, (payload->>'score')::int
               from raw.job_postings"""
    dsn = os.environ.get("DATABASE_URL", "dbname=jobs")
    with psycopg.connect(dsn) as conn:
        rows = conn.execute(query).fetchall()
    keys = ["id", "collected_on", "source", "title", "company", "location", "place_label", "url", "techs", "description", "score"]
    postings = []
    for row in rows:
        postings.append(dict(zip(keys, row)))
    return postings


def sheet_row(posting: dict) -> list:
    """Egy hirdetés sora a táblában, a COLUMNS sorrendjében.

    Parameters
    ----------
    posting : dict
        A hirdetés.

    Returns
    -------
    list
        A cellák értékei; a döntés és a megjegyzés üres.
    """
    text = posting["description"] or ""
    techs = posting["techs"]
    hungarian = is_hungarian(text)
    parts = split_sections(text)
    return [
        "",
        "",
        posting["title"],
        posting["company"],
        posting["location"],
        posting["place_label"],
        seniority(posting["title"]),
        experience(techs, text),
        language(techs, text),
        tools(techs),
        as_bullets(parts.get("tasks"), hungarian),
        as_bullets(parts.get("requirements"), hungarian),
        as_bullets(parts.get("nice"), hungarian),
        as_bullets(parts.get("other"), hungarian),
        posting["url"],
        posting["id"],
        posting["collected_on"],
    ]


def write_sheet(sample: list[dict], path: str) -> None:
    """Megírja az Excel-táblát: legördülő döntésoszlop, oszlopszélességek, tördelt cellák.

    Parameters
    ----------
    sample : list[dict]
        A minta hirdetései.
    path : str
        A kimeneti .xlsx fájl.
    """
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "címkék"
    headers = []
    for header, _ in COLUMNS:
        headers.append(header)
    ws.append(headers)
    for posting in sample:
        ws.append(sheet_row(posting))

    # The drop-down list of the decision column.
    choices = '"' + ",".join(LABELS) + '"'
    choice = DataValidation(type="list", formula1=choices, allow_blank=True)
    ws.add_data_validation(choice)
    choice.add(f"A2:A{len(sample) + 1}")

    # enumerate(..., start=1): the column numbers start at 1 (A).
    for i, (_, width) in enumerate(COLUMNS, start=1):
        letter = openpyxl.utils.get_column_letter(i)
        ws.column_dimensions[letter].width = width
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DDE7F3")
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = ws.dimensions
    wb.save(path)


def main() -> None:
    """Kisorsolja a mintát, megírja a táblát, és kiírja, miből mennyi került bele."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    postings = load_postings()
    ids = set()
    for posting in postings:
        ids.add(posting["id"])
    # "&" is the set intersection, "|" the union.
    emailed = emailed_ids() & ids
    applied = applied_ids(postings)
    sample = pick_sample(postings, emailed | applied, QUOTAS, args.seed)
    write_sheet(sample, args.out)

    counts = {}
    for posting in sample:
        name = band(posting["score"])
        counts[name] = counts.get(name, 0) + 1
    print(f"{len(sample)} postings -> {args.out}")
    print(f"  e-mailed: {len(emailed)}, applied: {len(applied)}, overlap: {len(emailed & applied)}")
    print(f"  by old score band: {dict(sorted(counts.items()))}")


if __name__ == "__main__":
    main()
