import re

# Frases de figuras Origins ambientadas en la estética vintage (NO son vintage)
ORIGINS_VINTAGE_STYLE_PHRASES = ("vintage sculpt",)
_DECADE_80S_RE = re.compile(
    r"\b(?:a[ñn]os\s*80s?|los\s*80s?|d[eé]cada\s+(?:de\s+)?los\s*80s?|80'?s)\b",
    re.IGNORECASE,
)


def check_is_vintage(text: str) -> bool:
    """
    Checks if the given text indicates a vintage item.
    Returns True if the text contains 'vintage' (case-insensitive),
    an 80s decade reference, or a 4-digit year in the range 1980-1989.
    """
    if not text:
        return False

    text_lower = re.sub(r"[-_]+", " ", text.lower())
    # Figuras Origins ambientadas en la línea vintage (p.ej. "Vintage Sculpt") NO son vintage
    for phrase in ORIGINS_VINTAGE_STYLE_PHRASES:
        text_lower = text_lower.replace(phrase, " ")
    if "vintage" in text_lower or _DECADE_80S_RE.search(text_lower):
        return True

    # Match any word boundaries containing a year between 1980 and 1989
    years = re.findall(r"\b(198[0-9])\b", text)
    if years:
        return True

    return False


# --- MOTU RELEVANCE & BRAND EXCLUSIONS ---
MOTU_CORE_KEYWORDS = [
    r"motu\b", r"masters?\s+of\s+the\s+universe\b", r"masters?\s+del\s+universo\b", r"maitres?\s+de\s+l\s*univers\b", r"maitres?\s+del\s+universo\b", r"maitres?\s+of\s+the\s+universe\b",
    r"he-man\b", r"heman\b", r"skeletor\b", r"origins\b", r"filmation\b", r"grayskull\b",
    r"snake\s+mountain\b", r"she-ra\b", r"shera\b", r"hordak\b", r"new\s+eternia\b", r"turtles\s+of\s+grayskull\b",
    r"sunman\b", r"sun-man\b", r"wundar\b", r"wun-dar\b", r"eternia\b", r"castle\s+grayskull\b", r"revelation\b",
    r"beast\s*man\b", r"man-at-arms\b", r"man\s+at\s+arms\b", r"teela\b", r"evil-lyn\b", r"evilyn\b",
    r"trap\s*jaw\b", r"mer-man\b", r"merman\b", r"tri-klops\b", r"triklops\b", r"ram\s*man\b",
    r"stratos\b", r"faker\b", r"panthor\b", r"clawful\b", r"kobra\s*khan\b", r"jitsu\b", r"fisto\b",
    r"buzz-off\b", r"buzzoff\b", r"webstor\b", r"whiplash\b", r"sy-klone\b", r"syklone\b", r"moss\s*man\b",
    r"two\s*bad\b", r"spikor\b", r"stinkor\b", r"snout\s*spout\b", r"extendar\b", r"rio\s*blast\b",
    r"rokkon\b", r"stonedar\b", r"dragstor\b", r"horde\s+trooper\b", r"multibot\b", r"modulok\b",
    r"mantenna\b", r"leech\b", r"grizzlor\b", r"scareglow\b", r"scare\s+glow\b", r"blast\s*attak\b",
    r"ninjor\b", r"clamp\s*champ\b", r"saurod\b", r"gwildor\b", r"blade\b", r"king\s+randor\b",
    r"sorceress\b", r"rattlor\b", r"tung\s*lashor\b", r"squeeze\b", r"snake\s*face\b",
    r"he-ro\b", r"hero\b", r"eldor\b", r"tila\b", r"man-e-faces\b", r"manefaces\b", r"mekaneck\b", r"zodac\b", r"zodak\b",
    r"king\s+hssss?\b", r"tytis\b", r"megator\b", r"laser\s+light\b", r"monstroid\b", r"spryor\b",
    r"castaspella\b", r"frosta\b", r"bow\b", r"glimmer\b", r"angella\b", r"netossa\b", r"mermista\b", r"spinnerella\b",
    r"perfuma\b", r"flutterina\b", r"peekablue\b", r"sweet\s+bee\b", r"double\s+trouble\b", r"entrapta\b",
    r"catra\b", r"scorpia\b", r"shadow\s*weaver\b", r"imp\b", r"octavia\b", r"fang\s*man\b",
    r"strong\s*arm\b", r"lizard\s*man\b", r"plundor\b", r"ikelator\b",
    r"attack\s*trak\b", r"battle\s*ram\b", r"wind\s*raider\b", r"zoar\b", r"screeech\b", r"point\s+dread\b", r"talon\s+fighter\b",
    r"fright\s+zone\b", r"land\s*shark\b", r"battle\s*bones\b", r"laser\s*bolt\b", r"rotar\b", r"twistoid\b",
    r"turbodactyl\b", r"bionatops\b", r"tyrantisaurus\b", r"lote\s+motu\b", r"figura\s+motu\b",
    r"orko\b", r"battle\s*cat\b", r"cringer\b", r"prince\s+adam\b", r"pr[ií]ncipe\s+adam\b",
    r"cartoon\s+collection\b", r"sketchbook\b", r"night\s*stalker\b", r"lady\s+slither\b",
    r"vypor\b", r"lord\s+gr'?asp\b", r"terroar\b", r"necro[\s-]*conda\b", r"reptilax\b",
    r"duplico\b", r"kol[\s-]*darr\b", r"despara\b", r"geldor\b", r"demo[\s-]*man\b",
    r"pig[\s-]*head\b", r"digitino\b", r"fang[\s-]*or\b", r"kamo\s*khan\b", r"sharella\b",
    r"snake\s+lair\b", r"hurricane\s+hordak\b",
]

_EXCLUDED_MERCHANDISE_RE = re.compile(
    r"\b(?:"
    r"mochila|portatodo|neceser|trolley|plumier|estuche|backpack|rucksack|wallet|cartera|billetera|"
    r"peluche|plush|camiseta|sudadera|hoodie|t[\s-]*shirt|tshirt|calcetines|socks|gorra|pijama|albornoz|tote\s*bag|"
    r"taza|mug|botella|felpudo|doormat|llavero|keychain|schl[üu]sselanh[äa]nger|"
    r"alfombrilla|mousepad|p[óo]ster|l[áa]mpara|puzzle|calendario|kalender|"
    r"audiolibro|artbook|coloring\s+book|juego\s+radiof[oó]nico|h[öo]rspiel|cd\s+retrofabrik"
    r")\b",
    re.IGNORECASE,
)
_URL_FALLBACK_EXCLUDED_MERCH_RE = _EXCLUDED_MERCHANDISE_RE


def is_excluded_motu_merchandise(text: str, url: str = "") -> bool:
    """
    Devuelve True si el título o la URL corresponden a merchandising no coleccionable
    (mochilas, peluches, CDs de audio, ropa, tazas, llaveros, puzzles, etc.).
    Preserva explícitamente figuras con calificadores 'Mini Comic' / 'Mini-Comic'.
    """
    combined = f"{text or ''} {re.sub(r'[-_/]+', ' ', url or '')}".strip()
    if not combined:
        return False
    return bool(_EXCLUDED_MERCHANDISE_RE.search(combined))


def validate_motu_relevance(text: str, url: str = "") -> tuple[bool, str]:
    """
    Validates if a given text title (and optional URL slug fallback for truncated titles)
    is relevant to the Masters of the Universe universe.
    Returns (True, '') if valid.
    Returns (False, 'Reason') if it should be auto-discarded (e.g. Pop, Funko, Big Jim, Masterverse).
    """
    if not text:
        return False, "Texto vacío"

    text_lower = text.lower()
    url_text = re.sub(r"[-_/]+", " ", url.lower()) if url else ""

    # 1. Exclusion List (Hard Blacklist)
    blacklist = {
        "funko": r"funko",
        "pop": r"\bpop\b|\bpops\b",
        "big jim": r"big[\s-]*jim",
        "masterverse": r"masterverse",
        "gi joe": r"gi[\s-]*joe|g\.i\.[\s-]*joe",
        "star wars": r"star\s*wars",
        "action man": r"action\s*man",
        "madelman": r"madelman",
        "geyperman": r"geyperman",
        "max steel": r"max\s*steel",
        "barbie": r"barbie",
        "marvel legends": r"marvel\s*legends?",
        "dc multiverse": r"dc\s*multiverse|dc\s*universe|mcfarlane"
    }

    combined_for_blacklist = f"{text_lower} {url_text}" if url_text else text_lower
    for brand, pattern in blacklist.items():
        if re.search(pattern, combined_for_blacklist):
            return False, f"Marca excluida detectada: {brand.capitalize()}"

    # 2. Inclusion List (MOTU Keywords)
    for pattern in MOTU_CORE_KEYWORDS:
        if re.search(pattern, text_lower):
            return True, ""

    # 3. URL Slug Fallback for truncated retail titles (e.g. PrestaShop '...')
    if url_text and not _URL_FALLBACK_EXCLUDED_MERCH_RE.search(f"{text_lower} {url_text}"):
        is_truncated = text_lower.rstrip().endswith(("...", "…"))
        has_motu_slug = (
            "/masters-of-the-universe/" in url.lower()
            or "turtles-of-grayskull" in url.lower()
            or "masters-del-universo" in url.lower()
        )
        if is_truncated or has_motu_slug:
            for pattern in MOTU_CORE_KEYWORDS:
                if re.search(pattern, url_text):
                    return True, ""

    return False, "No contiene ninguna palabra clave de Masters of the Universe"

