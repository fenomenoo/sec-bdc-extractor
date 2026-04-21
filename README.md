# BDC Portfolio Monitor — SEC Data Extractor

Extracts key metrics for a concentrated BDC portfolio from the SEC's monthly
[BDC Data Set](https://www.sec.gov/data-research/sec-markets-data/bdc-data-sets) ZIPs.

**Output:** a single CSV — `bdc_subset_YYYY_MM.csv` — ready to import into Google Sheets.

---

## Quick Start

```bash
# 1. Install dependencies (one-time)
pip install pandas

# 2. Download the latest monthly ZIP from the SEC
#    https://www.sec.gov/data-research/sec-markets-data/bdc-data-sets
#    Example filename: 2026_03_bdc.zip

# 3. Run the script
python extract_bdc_subset.py 2026_03_bdc.zip

# 4. Open bdc_subset_2026_03.csv in Google Sheets
```

---

## Requirements

| Requirement | Version |
|-------------|---------|
| Python      | 3.10+   |
| pandas      | 1.5+    |

Install with:
```bash
pip install pandas
```
No other third-party packages are needed — the script uses only the Python
standard library (`zipfile`, `re`, `io`, `argparse`) plus `pandas`.

---

## Running Each Month

Each month when the SEC publishes a new ZIP:

1. Go to https://www.sec.gov/data-research/sec-markets-data/bdc-data-sets
2. Download the latest ZIP (e.g. `2026_04_bdc.zip`)
3. Place it in the same folder as `extract_bdc_subset.py`
4. Run:
   ```bash
   python extract_bdc_subset.py 2026_04_bdc.zip
   ```
5. The script produces `bdc_subset_2026_04.csv` in the current folder.
6. Import into Google Sheets: **File → Import → Upload**.

> **Tip:** run with `--summary` to print a quick console table of NAV, NII,
> and dividends before opening the CSV.
> ```bash
> python extract_bdc_subset.py 2026_04_bdc.zip --summary
> ```

---

## Command-Line Options

```
python extract_bdc_subset.py <zip_file> [options]

Positional:
  zip_file          Path to the SEC BDC ZIP (e.g. 2026_03_bdc.zip)

Options:
  --out CSV         Custom output filename (default: bdc_subset_YYYY_MM.csv)
  --summary         Print per-BDC summary table to the console
  --debug           Print all tag names from num.txt (for troubleshooting)
  -h, --help        Show this help message
```

---

## Output Columns

| Column | Source | Notes |
|--------|--------|-------|
| `ticker` | Matched from CIK or company name | ARCC, FSK, BCSF … |
| `cik` | `sub.txt → cik` | SEC Central Index Key |
| `name` | `sub.txt → name` | Legal entity name |
| `period` | `sub.txt → period` | Filing period (YYYYMMDD) |
| `ddate` | `num.txt → ddate` | XBRL data date |
| `form` | `sub.txt → form` | 10-K, 10-Q, N-2, etc. |
| `adsh` | `sub.txt → adsh` | Accession number |
| **`nav_per_share`** | `num.txt: cef:NetAssetValuePerShare` | USD / share |
| **`nii_per_share`** | `num.txt: cef:NetInvestmentIncomeLossPerShare` | USD / share |
| **`dividends_per_share`** | `num.txt: us-gaap:CommonStockDividendsPerShareDeclared` | USD / share |
| **`dividend_coverage`** | Computed: `nii_per_share / dividends_per_share` | >1.0 = fully covered |
| **`debt_to_equity`** | Computed: `total_debt / net_assets` | BDC regulatory leverage |
| `net_assets` | `num.txt: us-gaap:AssetsNet` | USD (millions in filings) |
| `total_debt` | `num.txt: cef:BorrowingsAggregateAmount` | USD |
| `total_assets` | `num.txt: us-gaap:Assets` | USD |
| `shares_outstanding` | `num.txt: us-gaap:CommonStockSharesOutstanding` | Shares |
| **`non_accrual_pct_cost`** | Computed: `non_accrual_cost / total_portfolio_cost × 100` | % |
| **`non_accrual_pct_fv`** | Computed: `non_accrual_fv / total_portfolio_fv × 100` | % |
| `non_accrual_cost` | `num.txt: cef:InvestmentAtCostNonAccrualStatus` | USD |
| `non_accrual_fv` | `num.txt: cef:InvestmentAtFairValueNonAccrualStatus` | USD |
| `total_portfolio_cost` | `num.txt: us-gaap:InvestmentOwnedAtCost` | USD |
| `total_portfolio_fv` | `num.txt: us-gaap:InvestmentsFairValueDisclosure` | USD |
| **`first_lien_pct_fv`** | Computed: `first_lien_fv / total_portfolio_fv × 100` | % (see note) |
| `first_lien_fv` | `num.txt: cef:InvestmentAtFairValueSeniorSecuredFirstLien` | USD |
| `nii_total` | `num.txt: us-gaap:InvestmentIncomeNet` | USD (fallback for NII/share) |

**Bold** = the eight primary metrics requested.

### Notes on Field Availability

- **`first_lien_pct_fv`** — First-lien breakdowns come from the Schedule of
  Investments. XBRL tagging of this data varies by filer and is not universally
  present. If this column is blank, compute it in Google Sheets using the raw
  schedule data or check individual 10-Q/10-K filings on EDGAR.

- **`non_accrual_*`** — Present only when a BDC reports non-accrual investments.
  A blank cell means either zero non-accruals or the tag was not used.

- **`nii_per_share`** — If this column is blank but `nii_total` and
  `shares_outstanding` are present, compute in Google Sheets:
  `= nii_total / shares_outstanding`

---

## BDC Universe and CIK Map

| Ticker | Company | CIK |
|--------|---------|-----|
| ARCC   | Ares Capital Corporation | 1278752 |
| FSK    | FS KKR Capital Corp | 1559139 |
| BCSF   | Benefit Street Partners BDC / Franklin BSP Lending | 1655888 |
| BXSL   | Blackstone Secured Lending Fund | 1834974 |
| CGBD   | TCG BDC (Carlyle) — merged into BCSF ~2023 | 1655500 |
| CSWC   | Capital Southwest Corporation | 1301236 |
| GBDC   | Golub Capital BDC, Inc. | 1379785 |
| GLAD   | Gladstone Capital Corporation | 1273931 |
| MSDL   | Morgan Stanley Direct Lending Fund | 1855900 |
| NCDL   | Nuveen Churchill Direct Lending Corp | 1951156 |
| NMFC   | New Mountain Finance Corporation | 1496099 |
| OCSL   | Oaktree Specialty Lending Corp | 1655050 |
| TSLX   | Sixth Street Specialty Lending, Inc. | 1552198 |

CIKs can be verified at:
`https://efts.sec.gov/LATEST/search-index?q="<company name>"&forms=10-K`

To add a BDC to the universe, add its ticker to `TARGET_TICKERS` and its
`"CIK": "TICKER"` entry to `CIK_TO_TICKER` at the top of the script.

---

## Troubleshooting

### "No BDC filings matched in sub.txt"

1. Run with `--debug` to see what's in the file:
   ```bash
   python extract_bdc_subset.py 2026_03_bdc.zip --debug
   ```
2. Check that the printed `ZIP contents` list includes `sub.txt` and `num.txt`.
   If the files have different names, update the `_find_member()` patterns in
   `load_zip()`.
3. Verify the CIKs in `CIK_TO_TICKER` against the actual `cik` column in
   `sub.txt`. The SEC occasionally reassigns identifiers after mergers.

### "Zero tag matches" warning

Run with `--debug` to print the actual tag names in `num.txt` and compare
against the `METRIC_TAGS` dictionary in the script. Add any new tag names as
additional candidates in the appropriate list.

### Per-share metrics are blank

The BDC filed totals (not per-share). Use Google Sheets formulas:
```
=nii_total / shares_outstanding
```

---

## SEC Data File Schema Reference

The ZIP follows the **EDGAR Financial Data Set** layout (same as the quarterly
financial statement data sets). The two key files are:

### `sub.txt` — Filing Submissions

| Column   | Type   | Description |
|----------|--------|-------------|
| `adsh`   | string | Accession number — primary key, links to num.txt |
| `cik`    | int    | SEC Central Index Key |
| `name`   | string | Company name |
| `ticker` | string | Ticker symbol (may be blank for some filers) |
| `period` | int    | Period of report (YYYYMMDD) |
| `filed`  | int    | Date filed (YYYYMMDD) |
| `form`   | string | Form type (10-K, 10-Q, N-2, …) |

### `num.txt` — XBRL Numeric Values

| Column     | Type   | Description |
|------------|--------|-------------|
| `adsh`     | string | Accession number — foreign key to sub.txt |
| `tag`      | string | XBRL concept name (e.g. `cef:NetAssetValuePerShare`) |
| `version`  | string | Taxonomy namespace URI |
| `coreg`    | string | Co-registrant (blank = consolidated entity — preferred) |
| `ddate`    | int    | Period-end date (YYYYMMDD) |
| `qtrs`     | int    | Fiscal quarters: 0=instant, 1=quarterly, 4=annual |
| `uom`      | string | Unit of measure (USD, shares, pure) |
| `value`    | float  | Numeric value |
| `footnote` | string | Optional footnote |

Full documentation: https://www.sec.gov/files/bdc_readme.pdf

---

## Project Context

Built for a Harvard Agentic AI course project. Individual investor use only —
not investment advice.

Script written: April 2026.
