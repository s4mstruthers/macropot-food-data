"""Build products-nl.sqlite or products-gb.sqlite for Macropot from the Open Food Facts daily export.

Usage (Python 3.9+, standard library only):
    python3 build_products.py openfoodfacts-products.jsonl.gz products-nl.sqlite [--date YYYY-MM-DD] [--country nl|gb]

The input can be the full export or a pre-filtered copy of it (one JSON product
per line). README.md beside this file explains the output format, the flags and
the licence. This script is also the "method of making the alterations" that the
ODbL licence asks for, so publish it together with the database.
"""
import argparse
import collections
import datetime
import gzip
import html
import itertools
import json
import math
import multiprocessing
import os
import re
import sqlite3
import statistics
import sys

from tidy import F_ELSEWHERE, tidy

# One entry per country file: the country tag in the export, the GS1 prefix of barcodes issued there,
# the languages to take a name and photo from (best first), whether the Dutch layout for weighed items applies,
# and the country code for ranking by scans made there (None: rank by scans worldwide).
COUNTRIES = {
    "nl": {"tag": "en:netherlands", "prefix": "87", "langs": ["nl", None, "en"], "weighed": True, "rank": "nl",
           "shops": r"albert heijn|ah|jumbo|vomar|picnic|ekoplaza|dirk|g'?woon|de zaanse hoeve"},
    "gb": {"tag": "en:united-kingdom", "prefix": "50", "langs": ["en", None], "weighed": False, "rank": "gb",
           "shops": r"tesco|asda|sainsbury'?s|by sainsbury'?s|waitrose|morrisons|marks (?:&|and) spencer|m&s|ocado|iceland"},
}
COUNTRY = COUNTRIES["nl"]   # set from --country in main()

SCHEMA_VERSION = 3          # 3 added products.same and tidied names

# Bits of products.flags. Keep in step with README.md.
F_ENERGY = 1         # energy does not match protein, carbs, fat and fibre
F_ENERGY_UNIT = 2    # kcal looks like it was typed in kJ
F_SUM = 4            # nutrients add up to more than 100 g
F_SUGARS = 8         # sugars higher than carbohydrate
F_SATURATES = 16     # saturates higher than fat
F_RANGE = 32         # a value outside what is physically possible (it is set to NULL)
F_SALT = 64          # salt unusually high for this kind of product
F_PREPARED = 128     # values are for the prepared product, not as sold
F_INCOMPLETE = 256   # protein, carbs or fat missing
F_STORE_CODE = 512   # shop's own short code, which other shops may reuse
F_ZERO = 1024        # all zeros, but not a drink such as water
F_OFF_ERROR = 2048   # Open Food Facts' own checks report a nutrition error

NUTRIENTS = {  # output column -> name in the export
    "protein": "proteins", "carbs": "carbohydrates", "sugars": "sugars", "fat": "fat",
    "saturates": "saturated-fat", "fibre": "fiber", "salt": "salt",
}
SALTY = re.compile(r"salt|sauce|condiment|bouillon|broth|stock|seasoning|spice|soup|anchov|olive|soy|"
                   r"dressing|yeast|miso|herb|ham|bacon|cured|dried|caper|marinade|dehydrated", re.I)
LOW_ENERGY = re.compile(r"water|tea|coffee|sweetener|salt|soda|beverage|drink|vinegar|spice|herb|gum", re.I)


def number(value):
    """Return a finite float, or None."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def check_digit_ok(code):
    """GS1 check digit, for EAN-8, UPC-A and EAN-13."""
    total = sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(reversed(code[:-1])))
    return (10 - total % 10) % 10 == int(code[-1])


def price_code(code):
    """True for a Dutch weighed-item barcode: 2 + article number, a price check
    digit, the price in cents (4 digits), then the normal check digit. The price
    differs on every pack, so only the first seven digits name the product."""
    if not COUNTRY["weighed"] or len(code) != 13 or code[:2] not in ("21", "22", "23"):
        return False
    a, b, c, d = (int(x) for x in code[8:12])
    minus2 = lambda x: 2 * x - 2 * x // 10           # GS1 weighting factor "2-"
    minus5 = lambda x: 5 * x - 5 * x // 10           # GS1 weighting factor "5-"
    return (minus2(a) + minus2(b) + 3 * c + minus5(d)) * 3 % 10 == int(code[7])


def clean(text, limit=120):
    text = re.sub(r"\s+", " ", html.unescape(html.unescape(str(text or "")))).strip(" ,;-")
    return text[:limit].strip()


def pick_name(p):
    """The country's language first, then the product's main language."""
    langs, first = COUNTRY["langs"], COUNTRY["langs"][0]
    for key in [f"product_name_{l}" if l else "product_name" for l in langs] + [f"generic_name_{first}", "generic_name"]:
        name = clean(p.get(key))
        if len(name) > 1 and re.search(r"[^\W\d_]", name):
            return name
    return None


def pick_image(p):
    """Return e.g. 'nl.5' for front_nl.5.<size>.jpg, or None."""
    images = p.get("images") or {}
    fronts = {}
    selected = (images.get("selected") or {}).get("front") if isinstance(images, dict) else None
    for lang, entry in (selected or {}).items():
        fronts[lang] = entry
    for key, entry in (images.items() if isinstance(images, dict) else ()):
        if key.startswith("front_"):
            fronts[key[6:]] = entry
    for lang in [l or p.get("lang") for l in COUNTRY["langs"]] + sorted(fronts):
        rev = (fronts.get(lang) or {}).get("rev") if isinstance(fronts.get(lang), dict) else None
        if lang and rev and str(rev).isdigit() and re.fullmatch(r"[a-z]{2,3}", lang):
            return f"{lang}.{rev}"
    return None


def read_nutrients(p, stats):
    """Values per 100 g or 100 ml printed on the pack. Estimates are left out."""
    agg = dict((p.get("nutrition") or {}).get("aggregated_set") or {})
    found = agg.get("nutrients") or {}
    if not p.get("nutrition"):                       # older records keep the previous layout
        old = p.get("nutriments") or {}
        found = {k[:-5]: {"value": v, "unit": "kJ" if k == "energy_100g" else ""}
                 for k, v in old.items() if k.endswith("_100g") and not k.endswith("_prepared_100g")}
        agg["per"] = p.get("nutrition_data_per")
    if any(s.get("per") == "100ml" and s.get("source") != "estimate"
           for s in (p.get("nutrition") or {}).get("input_sets") or [] if isinstance(s, dict)):
        agg["per"] = "100ml"
    out = {}

    def printed(name):
        entry = found.get(name) or {}
        if entry.get("source") == "estimate":
            stats["estimated values left out"] += 1
            return None
        return number(entry.get("value"))

    for column, name in NUTRIENTS.items():
        out[column] = printed(name)
    if out["salt"] is None:
        sodium = printed("sodium")
        out["salt"] = None if sodium is None else sodium * 2.5
    kcal, kj = printed("energy-kcal"), printed("energy-kj")
    if kcal is None:
        if kj is None:
            kj = printed("energy")
            if kj is not None and (found["energy"].get("unit") or "").lower() == "kcal":
                kcal, kj = kj, None
        if kj is not None:
            kcal = kj / 4.184
    out["kcal"] = kcal
    extra = {"alcohol": printed("alcohol"), "polyols": printed("polyols")}
    return out, extra, agg


def check(n, extra, agg, p):
    """Return the flag bits and blank out impossible values."""
    flags = 0
    cats = " ".join(p.get("categories_tags") or [])
    limits = {"kcal": 905}
    for key in n:
        if n[key] is not None and not 0 <= n[key] <= limits.get(key, 100.5):
            flags |= F_RANGE
            # An impossible kcal is kept when it is clearly kJ, so the app can suggest the fix.
            if key != "kcal":
                n[key] = None
    kcal, pr, ca, fa = n["kcal"], n["protein"], n["carbs"], n["fat"]
    if None in (pr, ca, fa):
        flags |= F_INCOMPLETE
    else:
        polyols = min(extra["polyols"] or 0, ca)
        # EU label factors: protein 4, carbohydrate 4, polyols 2.4, fat 9, fibre 2, alcohol 7 kcal/g.
        expected = 4 * pr + 4 * (ca - polyols) + 2.4 * polyols + 9 * fa + 2 * (n["fibre"] or 0)
        alcohol = extra["alcohol"] or 0            # % vol, 0.789 g/ml
        expected += 7 * 0.789 * alcohol
        alcoholic = "alcoholic" in cats and "non-alcoholic" not in cats
        sweetened = re.search(r"sweetener|chewing-gum|candies|sugar-free", cats)
        gap = kcal - expected
        if abs(gap) > max(25, 0.2 * max(expected, kcal)) and not (alcoholic and gap > 0) and not (sweetened and gap < 0):
            flags |= F_ENERGY
            if expected > 5 and 3.6 <= kcal / expected <= 4.8:
                flags |= F_ENERGY_UNIT
        if pr + ca + fa + (n["fibre"] or 0) + (n["salt"] or 0) > 105:
            flags |= F_SUM
        if kcal == 0 and pr == ca == fa == 0 and not LOW_ENERGY.search(cats):
            flags |= F_ZERO
    if n["sugars"] is not None and ca is not None and n["sugars"] > ca + 0.5:
        flags |= F_SUGARS
    if n["saturates"] is not None and fa is not None and n["saturates"] > fa + 0.5:
        flags |= F_SATURATES
    if n["salt"] is not None and n["salt"] > 5 and not SALTY.search(cats):
        flags |= F_SALT
    if agg.get("preparation") == "prepared":
        flags |= F_PREPARED
    if any("nutrition" in t or "energy" in t for t in p.get("data_quality_errors_tags") or []):
        flags |= F_OFF_ERROR
    if kcal > 905 and not flags & F_ENERGY_UNIT:
        return None                                  # no usable energy value
    return flags


def popularity(p):
    """How often people scan it, for the order of search results. Higher is more.

    Worldwide scans favour French products, because most users are French. So the best place since 2024
    among scans in COUNTRY counts first ("top-500-gb-scans-2025")."""
    world = int(number(p.get("unique_scans_n")) or 0)
    found = re.findall(rf"top-(\d+)-{COUNTRY['rank']}-scans-(20\d\d)", " ".join(p.get("popularity_tags") or []))
    places = [int(place) for place, year in found if int(year) >= 2024]
    return (100_000 // min(places) * 1000 if places else 0) + min(world, 999)


def elsewhere(p):
    """True for a product that was only ever recorded in other countries: not tagged with this one, and never
    among its most scanned. Three kinds stay, although a volunteer abroad added them: products with no country
    filled in, own brands of shops here (Albert Heijn is in Belgium too, Tesco in Ireland), and Dutch packs with
    a Dutch barcode. English is spoken in too many countries to say anything about the UK."""
    tags = p.get("countries_tags") or []
    if re.match(rf"\s*(?:{COUNTRY['shops']})\b", f"{p.get('brands') or p.get('product_name') or ''}", re.I):
        return False
    if COUNTRY["langs"][0] == "nl" and p.get("lang") == "nl":
        return False
    scanned_here = any(f"-{COUNTRY['rank']}-scans-" in t for t in p.get("popularity_tags") or [])
    return bool(tags) and COUNTRY["tag"] not in tags and not scanned_here


def read_lines(lines):
    """Convert a batch of export lines. Runs in a worker process."""
    stats, out = collections.Counter(), []
    issued = re.compile(rf"0*{COUNTRY['prefix']}\d{{11}}$")
    for line in lines:
        p = json.loads(line)
        sold = COUNTRY["tag"] in (p.get("countries_tags") or [])
        # Barcodes issued in the country, for products not tagged with it yet.
        if not sold and not issued.match(str(p.get("code") or "")):
            continue
        stats["seen: sold in the country" if sold else "seen: barcode issued in the country only"] += 1
        row = convert(p, stats)
        if row:
            seen = p.get("allergens_tags") or None      # None: nobody filled them in
            out.append((str(p["code"]), sold, row, seen))
    return stats, out


def batches(f, size=500):
    while chunk := list(itertools.islice(f, size)):
        yield chunk


def convert(p, stats):
    """Turn one export product into a row, or None. stats says why it was left out."""
    if p.get("product_type") not in (None, "food"):
        stats["left out: not food"] += 1
        return None
    raw = str(p.get("code") or "")
    digits = raw.lstrip("0")
    if not raw.isdigit() or not 5 < len(digits) <= 13:
        stats["left out: not a shop barcode"] += 1
        return None
    code = digits.zfill(8 if len(digits) <= 8 else 13)
    if not check_digit_ok(code):
        stats["left out: barcode fails its check digit"] += 1
        return None
    name = pick_name(p)
    if not name:
        stats["left out: no name"] += 1
        return None
    n, extra, agg = read_nutrients(p, stats)
    if n["kcal"] is None or n["kcal"] < 0:
        stats["left out: no energy value"] += 1
        return None
    flags = check(n, extra, agg, p)
    if flags is None:
        stats["left out: impossible energy value"] += 1
        return None
    if price_code(code):
        code = code[:7] + "000000"                   # one row for every pack of this product
    elif code[0] == "2" or (len(code) == 8 and code[0] == "0") or (len(code) == 13 and code[:2] == "02"):
        flags |= F_STORE_CODE
    if elsewhere(p):
        flags |= F_ELSEWHERE
    brand = clean(str(p.get("brands") or "").split(",")[0], 60) or None
    quantity = clean(p.get("quantity"), 30) or None
    unit = str(p.get("product_quantity_unit") or "").lower()
    ml = agg.get("per") == "100ml" or unit == "ml" or bool(
        not unit and re.search(r"\d\s*(ml|cl|dl|l|liter|litre)\b", quantity or "", re.I))
    serving = number(p.get("serving_quantity"))
    if serving is not None and not 0 < serving <= 1000:
        serving = None

    def short(value, places):
        return None if value is None else round(value, places)

    return (int(code), name, brand, quantity, short(serving, 1), int(ml), short(n["kcal"], 0),
            *(short(n[k], 1) for k in ("protein", "carbs", "sugars", "fat", "saturates", "fibre")),
            short(n["salt"], 2), flags, pick_image(p), popularity(p))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("target")
    ap.add_argument("--date", default=datetime.date.today().isoformat())
    ap.add_argument("--limit", type=int, help="keep only the most scanned N products (for a sample)")
    ap.add_argument("--country", choices=sorted(COUNTRIES), default="nl")
    ap.add_argument("--scanned", action="store_true", help="keep only products with a place among scans in the country")
    a = ap.parse_args()
    global COUNTRY
    COUNTRY = COUNTRIES[a.country]
    stats, rows, weighed, allergens = collections.Counter(), {}, collections.defaultdict(list), {}
    with gzip.open(a.source, "rt", encoding="utf-8") as f, multiprocessing.get_context("fork").Pool() as pool:
        for found, converted in pool.imap(read_lines, batches(f)):
            stats.update(found)
            for full, sold, row, seen in converted:
                if price_code(full):
                    # The photo sits under the full barcode, so keep that beside the photo name.
                    photo = f"{full}/{row[15]}" if row[15] else None
                    weighed[row[0]].append(row[:15] + (photo,) + row[16:])
                    continue
                stats["kept: sold in the country" if sold else "kept: barcode issued in the country only"] += 1
                if row[0] not in rows or row[16] > rows[row[0]][16]:
                    rows[row[0]], allergens[row[0]] = row, seen
    # Weighed items: many entries, one per price. Keep the one closest to the middle, if they agree.
    for code, group in weighed.items():
        stats["weighed-item entries read"] += len(group)
        middle = statistics.median(r[6] for r in group)
        close = [r for r in group if abs(r[6] - middle) <= max(15, 0.15 * middle)]
        if len(close) * 3 < len(group) * 2:          # fewer than two thirds agree
            stats["left out: weighed items whose entries disagree"] += 1
            continue
        best = min(close, key=lambda r: (bin(r[14]).count("1"), abs(r[6] - middle), r[15] is None, -r[16]))
        rows[code] = best[:3] + (None,) + best[4:16] + (sum(r[16] for r in group),)
        stats["kept: weighed items"] += 1
    data = sorted(rows.values())
    if a.scanned:
        data = [r for r in data if r[16] >= 1000]     # has a place among scans in the country
    if a.limit:
        data = sorted(sorted(data, key=lambda r: -r[16])[:a.limit])
    data = [list(r) for r in data]
    shown, tidied = tidy(data, allergens)
    data = [r + [shown[r[0]]] for r in data]
    if os.path.exists(a.target):
        os.remove(a.target)
    db = sqlite3.connect(a.target)
    db.executescript("""
        PRAGMA journal_mode=DELETE; PRAGMA page_size=4096;
        CREATE TABLE products(code INTEGER PRIMARY KEY, name TEXT NOT NULL, brand TEXT, quantity TEXT,
          serving_g REAL, is_ml INTEGER NOT NULL, kcal REAL NOT NULL, protein REAL, carbs REAL, sugars REAL,
          fat REAL, saturates REAL, fibre REAL, salt REAL, flags INTEGER NOT NULL, image TEXT,
          popularity INTEGER NOT NULL, same INTEGER);
        CREATE VIRTUAL TABLE search USING fts5(name, brand, content='', columnsize=0, detail=column,
          prefix='2 3', tokenize="unicode61 remove_diacritics 2");
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
    """)
    db.executemany(f"INSERT INTO products VALUES({','.join('?' * 18)})", data)
    db.execute("INSERT INTO search(rowid,name,brand) SELECT code,name,brand FROM products WHERE same = code")
    db.execute("INSERT INTO search(search) VALUES('optimize')")
    db.executemany("INSERT INTO meta VALUES(?,?)", {
        "source": "Open Food Facts, https://openfoodfacts.org", "date": a.date,
        "licence": "Open Database License (ODbL) 1.0, https://opendatacommons.org/licenses/odbl/1-0/",
        "credit": "Contains information from Open Food Facts, which is made available here under the "
                  "Open Database License (ODbL).",
        "version": str(SCHEMA_VERSION), "rows": str(len(data))}.items())
    db.commit()
    db.execute("VACUUM")
    db.close()
    stats["rows"] = len(data)
    stats["shown in search"] = sum(r[0] == r[-1] for r in data)
    stats["tidied"] = dict(sorted(tidied.items()))
    json.dump(stats, sys.stdout, indent=1, sort_keys=True)
    print()


if __name__ == "__main__":
    main()
