# Food data for Macropot

Supermarket products and small pack photos for the free iPhone app Macropot. Made from [Open Food Facts](https://openfoodfacts.org), a database that volunteers fill in, and tidied with the scripts here. The people behind Open Food Facts, and the shops and brands in it, have no part in Macropot.

Volunteers can make mistakes and recipes change, so the pack is right if it differs. **Never use these files to check for allergens.**

| File | What it holds |
|---|---|
| `data/products-gb.sqlite` | 203,937 products sold in the UK, or with a barcode issued there |
| `data/products-gb-scanned.sqlite` | The 75,850 of them that people in the UK scan most |
| `data/products-nl.sqlite` | 100,785 products sold in the Netherlands, or with a barcode issued there |
| `data/photos-gb.sqlite` | 4,972 small photos of the most scanned UK packs, by barcode |
| `data/photos-nl.sqlite` | 4,850 small photos of the most scanned Dutch packs, by barcode |

## Licences

- **Products:** [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/). You may use, change and share these files. Credit Open Food Facts, and share a changed version under the same licence. Credit line: "Contains information from [Open Food Facts](https://openfoodfacts.org), which is made available here under the [Open Database License (ODbL)](https://opendatacommons.org/licenses/odbl/1-0/)." The contents are under the [Database Contents License](https://opendatacommons.org/licenses/dbcl/1-0/).
- **Photos:** Open Food Facts contributors, [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/). Cropped and made smaller. The page of each photo is `https://world.openfoodfacts.org/product/` followed by the barcode. The licence covers the photo. Pack designs, names and logos still belong to their makers.

## The product tables

`products`, one row per barcode. Values are per 100 g, or per 100 ml when `is_ml` is 1. `NULL` means unknown, never zero.

- `code`: the barcode as a number, without leading zeros
- `name`, `brand`, `quantity` (as printed), `serving_g`
- `kcal`, then `protein`, `carbs`, `sugars`, `fat`, `saturates`, `fibre`, `salt` in grams
- `flags`: the marks below, added together
- `image`: the photo's name at Open Food Facts
- `popularity`: higher means scanned more. Scans in the file's own country since 2024 come first, then scans worldwide
- `same`: the barcode that search shows for this product. Its own barcode for most rows, another one for a duplicate, and `NULL` when search leaves it out

`search`: full text search (FTS5) over name and brand, with only the rows that search shows:

    SELECT p.* FROM search JOIN products p ON p.code = search.rowid
    WHERE search MATCH 'houmous*' ORDER BY p.popularity DESC LIMIT 30;

To look up a scanned barcode, use `products.code` and not `search`. Every barcode is still there.

| Flag | Meaning |
|---|---|
| 1 | Energy does not match protein, carbs, fat and fibre |
| 2 | kcal looks like it was typed in kJ |
| 4 | Nutrients add up to more than 105 g |
| 8 | Sugars higher than carbs |
| 16 | Saturates higher than fat |
| 32 | An impossible value, set to `NULL` |
| 64 | Salt over 5 g where that is unusual |
| 128 | Values are for the prepared product |
| 256 | Protein, carbs or fat missing |
| 512 | A shop's own code, which another shop may reuse |
| 1024 | All zeros, and not obviously a drink, salt or similar |
| 2048 | Open Food Facts' own checks report a nutrition error |
| 4096 | The name looks like text read off a label by a machine |
| 8192 | Only recorded in other countries |

## What gets tidied

The rules are in `scripts/tidy.py` and run on every update. They never make up or change a figure.

| Rule | UK | Netherlands |
|---|---|---|
| Brand: one spelling | 21,057 | 14,351 |
| Country: only recorded elsewhere, left out of search | 38,333 | 33,432 |
| Duplicates: entries folded into another one | 1,160 | 560 |
| Duplicates: products that had them | 962 | 468 |
| Figures: impossible, marked and left out of search | 2,316 | 684 |
| Name: brand written twice | 5 | 12 |
| Name: capitals | 4,360 | 1,396 |
| Name: label marks removed | 15 | 40 |
| Name: looks like label text, left out of search | 134 | 87 |
| Name: pack size removed, shown beside it | 685 | 972 |
| Name: price removed | 50 | 2 |
| Name: starts with a capital | 6,721 | 3,008 |
| Name: stray code removed | 35 | 24 |
| Name: stray signs removed | 73 | 58 |
| Rows in the file | 203,937 | 100,785 |
| Rows that search shows | 162,713 | 66,428 |

- **Duplicates** have the same brand, name, figures and recorded allergens, and only differ in barcode or pack size. If the figures or allergens differ, or one has allergens filled in and the other doesn't, both stay.
- **Only recorded elsewhere:** the barcode was issued in this country, but volunteers only recorded the product abroad, such as a Dutch brand's French packs. Own brands of shops in the country stay in search, and so do Dutch packs in the Dutch file. A few hidden ones may be on sale here after all. Their barcodes still scan.
- **Impossible** means kJ typed as kcal, over 100 g of one thing in 100 g, all zeros, protein, carbs and fat above 105 g together, or sugars or saturates clearly above their total. Smaller mismatches keep a mark and stay in search.
- Left out altogether: products with no name, no energy value, or a barcode that fails its check digit.

## Making it again

    python3 -m unittest discover scripts     # test the rules
    scripts/update.sh gb                     # or nl

`scripts/thumbs.py` and `scripts/pack_photos.py` make the photo files from the [Open Food Facts image bucket](https://openfoodfacts.github.io/openfoodfacts-server/api/aws-images-dataset). They need Pillow. New photos have to be looked through before they go in: `skip-photos.txt` lists the ones left out so far: broken, not showing the pack, or with a person in view.
