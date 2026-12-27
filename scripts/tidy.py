"""Tidy the products that volunteers typed in: names, brands, and one entry in search per product.

build_products.py calls this on every build, so each update is tidied the same way. Rules:

- Nothing is made up. A missing value stays missing, and figures are never changed here.
- Every barcode keeps its own row, so scanning always works. Tidying only decides what search shows.
- Products count as the same only when brand, name, all figures and the recorded allergens are equal.
"""
import collections
import re
import unicodedata

F_ELSEWHERE = 8192   # only recorded in other countries, so search leaves it out
F_NAME = 4096        # the name looks like text read off a label by a machine, so search leaves it out

KEEP_CAPS = set("BBQ UHT XL XXL USA UK EU NZ TV BLT IPA AH PLUS M&S BCAA EAA CBD MCT WPC DHA EPA KFC TGI NYC II III IV VI".split())
UNITS = r"(?:kg|gr|g|ml|cl|dl|l)"
PRICE = re.compile(r"^[£€] ?\d+(?:[.,]\d+)?\b\s*|[\s(]*[£€] ?\d+(?:[.,]\d+)?\)?(?: (?:rrp|pmp))?$", re.I)
JUNK = re.compile(r"\bkcal\b|\b\d+ ?kj\b|gtin|nutri-?score|£ ?\d|€ ?\d|\*{2,}|\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}\b", re.I)


def fold(text):
    """For comparing: no capitals, accents, apostrophes or punctuation."""
    text = "".join(c for c in unicodedata.normalize("NFD", (text or "").replace("ß", "ss")) if not unicodedata.combining(c))
    return re.sub(r"[^\w%&]+", " ", re.sub(r"['’`´]", "", text.casefold())).strip()


def impossible(r):
    """True for figures that can't be right. Scanning still finds the product, marked; search doesn't offer it.

    Small mismatches stay in search with their mark: rounding, or a foreign label that counts fibre as carbs."""
    protein, carbs, sugars, fat, saturates = r[7:12]
    return bool(r[14] & (2 | 32 | 1024)               # kJ typed as kcal, over 100 g of one thing, all zeros
                or sum(x or 0 for x in (protein, carbs, fat)) > 105
                or None not in (sugars, carbs) and sugars > carbs + 5
                or None not in (saturates, fat) and saturates > fat + 2)


def quiet(text):
    """LEMON SLICES becomes Lemon slices. Short names, codes and known abbreviations stay."""
    if len(text) <= 4 or not text.isupper():
        return text
    words = [w if w.strip("(),.") in KEEP_CAPS or any(c.isdigit() for c in w) else w.lower() for w in text.split(" ")]
    text = " ".join(words)
    return text[:1].upper() + text[1:]


def tidy_name(name, brand, quantity, count):
    """Return the tidied name. count notes which rules changed something."""
    def step(rule, new):
        nonlocal name
        new = re.sub(r"\s+", " ", new).strip(" ,;-")
        if len(new) > 1 and re.search(r"[^\W\d_]", new) and new != name:
            count[rule] += 1
            name = new

    if len(PRICE.findall(name)) == 1:
        step("name: price removed", PRICE.sub("", name))
    step("name: label marks removed", re.sub(r"[\s-]*\bnutri-?score(?: [A-E]{1,5})?$|\*+$", "", name, flags=re.I))
    # A long number at the start or end is a barcode or article number.
    step("name: stray code removed", re.sub(r"^\W*\d{6,}\W*|[\s(-]*\b\d{6,}\)?$", "", name))
    step("name: stray signs removed", re.sub(r"\\+", "", re.sub(r"\s*\|\s*", ", ", name.replace("_", " "))))
    # "Marmalade 340G" with 340 g as the pack size: the size is shown beside the name already.
    size = re.search(rf"^(.*[^\W\d].*?)[\s,(-]+(\d+(?:[.,]\d+)?) ?({UNITS})\)?$", name, re.I)
    if size and quantity and not re.search(r"(\bx|×|\bper|\d)$", size[1], re.I):
        pack = re.fullmatch(rf"(\d+(?:[.,]\d+)?) ?({UNITS})\.?", quantity.strip(), re.I)
        if pack and pack[1].replace(",", ".") == size[2].replace(",", ".") and pack[2][0].lower() == size[3][0].lower():
            step("name: pack size removed, shown beside it", size[1])
    # "Tesco Tesco Houmous"
    if brand:
        step("name: brand written twice", re.sub(rf"^({re.escape(brand)})\s+{re.escape(brand)}\b", r"\1", name, flags=re.I))
    step("name: capitals", quiet(name))
    if name[:1].islower() and not re.match(r"\w[A-Z]|\w-", name):
        step("name: starts with a capital", name[0].upper() + name[1:])
    return name


def tidy(rows, allergens):
    """rows: lists in the order of the products table, changed in place. allergens: code -> set, or None if unknown.

    Returns (code -> code of the entry that search shows, or None when search leaves it out, counts)."""
    count = collections.Counter()
    # One spelling per brand: the most used one that isn't all capitals, if there is one.
    spellings = collections.defaultdict(collections.Counter)
    for r in rows:
        if r[2]:
            spellings[fold(r[2]) or r[2]][r[2]] += 1
    best = {}
    for key, found in spellings.items():
        calm = {b: n for b, n in found.items() if not b.isupper() and not b.islower()}
        if not calm or len(key) <= 4:                 # HP and M&S are written in capitals
            calm = found
        # When two are used as often, the one with more capital letters: The Collective Great Dairy.
        best[key] = max(calm, key=lambda b: (calm[b], sum(w[0].isupper() for w in b.split()), b))
    groups = collections.defaultdict(list)
    shown = {}
    for r in rows:
        if r[2]:
            new = best[fold(r[2]) or r[2]]
            if new != r[2]:
                count["brand: one spelling"] += 1
                r[2] = new
        r[1] = tidy_name(r[1], r[2], r[3], count)
        if JUNK.search(r[1]) and not re.search(r"^\d+ ?kcal", r[1], re.I):
            r[14] |= F_NAME
            count["name: looks like label text, left out of search"] += 1
        wrong = impossible(r)
        if r[14] & F_ELSEWHERE:
            count["country: only recorded elsewhere, left out of search"] += 1
        if wrong or r[14] & (F_NAME | F_ELSEWHERE):
            shown[r[0]] = None
            if wrong:
                count["figures: impossible, marked and left out of search"] += 1
            continue
        shown[r[0]] = r[0]
        name, brand = fold(r[1]), fold(r[2])
        if not brand or None in (r[7], r[8], r[10]):
            continue                                  # too little to be sure it is the same product
        if name.startswith(brand + " "):
            name = name[len(brand) + 1:]
        known = allergens.get(r[0])
        # is_ml, all eight figures, as sold or prepared, allergens
        groups[(name, brand, tuple(r[5:14]), r[14] & 128, None if known is None else frozenset(known))].append(r)
    for same in groups.values():
        if len(same) < 2:
            continue
        first = max(same, key=lambda r: (-bin(r[14] & ~256).count("1"), r[15] is not None, r[16], -r[0]))
        first[16] = max(r[16] for r in same)
        for r in same:
            shown[r[0]] = first[0]
        count["duplicates: entries folded into another one"] += len(same) - 1
        count["duplicates: products that had them"] += 1
    return shown, count
