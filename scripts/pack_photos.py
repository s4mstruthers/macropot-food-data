"""Put the small photos of thumbs.py in one file, so an app can fetch them all in one go.

Usage: python3 pack_photos.py folder_with_webp photos-gb.sqlite skip-photos.txt
skip-photos.txt lists barcodes whose photo is broken or shows no food pack, found by looking through them.
"""
import datetime, pathlib, sqlite3, sys

folder, target, skip = sys.argv[1:4]
skipped = {line.split()[0] for line in open(skip) if line.strip() and not line.startswith("#")}
files = [f for f in pathlib.Path(folder).glob("*.webp") if f.stem not in skipped]
pathlib.Path(target).unlink(missing_ok=True)
db = sqlite3.connect(target)
db.executescript("""CREATE TABLE photos(code INTEGER PRIMARY KEY, webp BLOB NOT NULL);
                    CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;""")
db.executemany("INSERT INTO photos VALUES(?,?)", sorted((int(f.stem), f.read_bytes()) for f in files))
db.executemany("INSERT INTO meta VALUES(?,?)", {
    "source": "Open Food Facts, https://openfoodfacts.org", "date": datetime.date.today().isoformat(), "rows": str(len(files)),
    "licence": "CC BY-SA 3.0, https://creativecommons.org/licenses/by-sa/3.0/",
    "credit": "Photos: Open Food Facts contributors, CC BY-SA 3.0. Cropped and made smaller."}.items())
db.commit(); db.execute("VACUUM"); print(len(files), "photos")
