#!/usr/bin/env bash
# Rebuild the product files from today's Open Food Facts export.
# Usage: scripts/update.sh gb|nl [output folder]
# The 14 GB export is filtered while it downloads, so about 3 GB of free disk is enough. Takes about 20 minutes.
set -euo pipefail
country="${1:?Give a country: gb or nl}"
here="$(cd "$(dirname "$0")" && pwd)"
out="${2:-$here/../data}"
case "$country" in
  gb) tag=united-kingdom prefix=50 least=180000 ;;
  nl) tag=netherlands prefix=87 least=90000 ;;
  *) echo "Unknown country: $country" >&2; exit 1 ;;
esac
url="${OFF_URL:-https://openfoodfacts-ds.s3.eu-west-3.amazonaws.com/openfoodfacts-products.jsonl.gz}"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# A quick text filter first; build_products.py then checks the country properly.
curl -sS --fail "$url" | gunzip -c \
  | LC_ALL=C grep -F -e "\"en:$tag\"" -e "\"code\":\"$prefix" | gzip -1 > "$tmp/part.jsonl.gz"
build() { python3 "$here/build_products.py" "$tmp/part.jsonl.gz" "$tmp/$1.sqlite" --country "$country" --date "$(date -u +%F)" "${@:2}" > "$tmp/$1.json"; }
build "products-$country"

# Refuse a file that is suspiciously small, so a broken export never replaces a good one.
rows="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["rows"])' "$tmp/products-$country.json")"
if [ "$rows" -lt "$least" ]; then echo "Only $rows products; keeping the old files." >&2; exit 1; fi
if [ "$country" = gb ]; then build products-gb-scanned --scanned; fi
mv "$tmp"/products-* "$out/"
echo "$rows products written to $out/products-$country.sqlite"
