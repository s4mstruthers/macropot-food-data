"""Make small pack photos from the Open Food Facts image bucket on AWS.

Usage: python3 thumbs.py uk.jsonl.gz products-gb.sqlite out_folder [--top 400] [--size 150]

For each of the most scanned products it takes the original photo that the front picture was cut from,
repeats the crop and turn that Open Food Facts recorded, and saves a small WebP named after the barcode.
Photos: Open Food Facts contributors, CC BY-SA 3.0. The small copies fall under the same licence.
"""
import argparse, concurrent.futures as cf, gzip, io, json, os, re, sqlite3, urllib.request
from PIL import Image, ImageOps

CODE = re.compile(r'"code":"(\d+)"')
BASE = "https://openfoodfacts-images.s3.eu-west-3.amazonaws.com/data/"


def folder(code):
    c = code.lstrip("0").zfill(13)
    return f"{c[:3]}/{c[3:6]}/{c[6:9]}/{c[9:]}"


def front(p, lang):
    """The front photo entry in this language, as the database chose it."""
    im = p.get("images") or {}
    return ((im.get("selected") or {}).get("front") or {}).get(lang) or im.get(f"front_{lang}") or {}


def number(v):
    try: return float(v)
    except (TypeError, ValueError): return -1.0


def cut(img, g):
    """Turn first, then crop, in the coordinates of the 400 or full size photo."""
    angle = int(number(g.get("angle", 0))) if g.get("angle") else 0
    if angle: img = img.rotate(-angle, expand=True)
    x1, y1, x2, y2 = (number(g.get(k)) for k in ("x1", "y1", "x2", "y2"))
    if x2 > x1 >= 0 and y2 > y1 >= 0:
        # Coordinates belong to the 400 px copy, unless the record says "full".
        k = 1.0 if g.get("coordinates_image_size") == "full" else max(img.size) / 400
        img = img.crop((int(x1 * k), int(y1 * k), min(img.width, int(x2 * k)), min(img.height, int(y2 * k))))
    return img


def fetch(url):
    with urllib.request.urlopen(url, timeout=30) as r: return r.read()


def make(job):
    code, raw, entry, out, size = job
    try:
        g = entry.get("generation") or entry
        # A crop needs the full photo to stay sharp, unless enough of the 400 px copy is left.
        side = max(number(g.get("x2")) - number(g.get("x1")), number(g.get("y2")) - number(g.get("y1")))
        cropped = number(g.get("x2")) > 0 and (g.get("coordinates_image_size") == "full" or side < size)
        data = fetch(f"{BASE}{folder(raw)}/{entry['imgid']}{'' if cropped else '.400'}.jpg")
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
        full = (img.width, img.height)
        img = cut(img, g)
        if min(img.size) < 20: return code, "too small", 0
        img.thumbnail((size, size), Image.LANCZOS)
        path = os.path.join(out, f"{code}.webp")
        img.save(path, "WEBP", quality=70, method=4)
        return code, "ok", os.path.getsize(path)
    except Exception as e:
        return code, type(e).__name__ + " " + str(getattr(e, "code", "")), 0


def main():
    a = argparse.ArgumentParser()
    a.add_argument("source"); a.add_argument("db"); a.add_argument("out")
    a.add_argument("--top", type=int, default=400); a.add_argument("--size", type=int, default=150)
    a.add_argument("--codes", help="a file with barcodes to use instead of the most scanned ones")
    a = a.parse_args(); os.makedirs(a.out, exist_ok=True)
    db = sqlite3.connect(a.db)
    if a.codes:
        chosen = set(map(int, open(a.codes).read().split()))
        want = {c: i for c, i in db.execute("SELECT code,image FROM products WHERE image IS NOT NULL") if c in chosen}
    else:
        want = dict(db.execute("SELECT code,image FROM products WHERE image IS NOT NULL AND same = code ORDER BY popularity DESC LIMIT ?", (a.top,)))
    asked = len(want)
    # Weighed items have one row for many barcodes; the photo then sits under "full barcode/photo name".
    want = {int(i.split("/")[0]) if "/" in i else c: (c, i.split("/")[-1]) for c, i in want.items()}
    jobs = []
    for line in gzip.open(a.source, "rt", encoding="utf-8"):
        # Reading every product in full is slow, so look for the barcode first.
        if not any(int(c) in want for c in CODE.findall(line)): continue
        p = json.loads(line); raw = str(p.get("code") or "")
        if raw.isdigit() and int(raw) in want:
            code, photo = want.pop(int(raw))
            e = front(p, photo.split(".")[0])
            if e.get("imgid"): jobs.append((code, raw, e, a.out, a.size))
    with cf.ProcessPoolExecutor(16) as ex: results = list(ex.map(make, jobs, chunksize=8))
    ok = [r for r in results if r[1] == "ok"]
    why = {}
    for r in results: why[r[1]] = why.get(r[1], 0) + 1
    print(json.dumps({"asked": asked, "with a source photo": len(jobs), "result": why,
                      "average bytes": round(sum(r[2] for r in ok) / max(1, len(ok)))}))


if __name__ == "__main__":
    main()
