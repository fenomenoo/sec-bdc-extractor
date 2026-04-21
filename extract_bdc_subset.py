#!/usr/bin/env python3
"""
extract_bdc_subset.py — SEC BDC Data Set Extractor
====================================================
Reads a monthly SEC BDC Data Set ZIP file and outputs a focused CSV
containing key metrics for a targeted BDC universe.

Data source:
    https://www.sec.gov/data-research/sec-markets-data/bdc-data-sets
Documentation:
    https://www.sec.gov/files/bdc_readme.pdf

ZIP layout (per readme):
    <zip>/datasets/sub.tsv   — submissions (one row per filing)
    <zip>/datasets/num.tsv   — XBRL numeric values
    <zip>/datasets/tag.tsv   — tag definitions
    <zip>/datasets/pre.tsv   — presentation
    <zip>/datasets/cal.tsv   — calculations
    <zip>/datasets/txt.tsv   — non-numeric text values
    <zip>/soi.tsv            — Schedule of Investments (separate from datasets/)

All files: UTF-8, tab-delimited, lowercase column headers.

Usage:
    python extract_bdc_subset.py 2026_03_bdc.zip
    python extract_bdc_subset.py 2026_03_bdc.zip --out my_output.csv
    python extract_bdc_subset.py 2026_03_bdc.zip --summary
    python extract_bdc_subset.py 2026_03_bdc.zip --debug
"""

import sys
import zipfile
import io
import re
import argparse
from pathlib import Path

import pandas as pd

# ══════════════════════════════════════════════════════════════════════════════
# CONFIGURATION
# ══════════════════════════════════════════════════════════════════════════════

TARGET_TICKERS = [
    "ARCC", "FSK",  "BCSF", "BXSL", "CGBD", "CSWC",
    "GBDC", "GLAD", "MSDL", "NCDL", "NMFC", "OCSL", "TSLX",
]

# CIK (as string, no leading zeros) → ticker.
# SUB table has no ticker column, so CIK is the primary match key.
# Verify CIKs at: https://efts.sec.gov/LATEST/search-index?q="<company name>"
CIK_TO_TICKER = {
    "1278752": "ARCC",  # Ares Capital Corporation
    "1559139": "FSK",   # FS KKR Capital Corp
    "1655888": "BCSF",  # Franklin BSP Lending Corp (f/k/a Benefit Street Partners BDC)
    "1834974": "BXSL",  # Blackstone Secured Lending Fund
    "1655500": "CGBD",  # TCG BDC (merged into BCSF ~2023; likely absent from recent ZIPs)
    "1301236": "CSWC",  # Capital Southwest Corp  [Mar 31 FY -> expect in June ZIP]
    "1379785": "GBDC",  # Golub Capital BDC, Inc.
    "1273931": "GLAD",  # Gladstone Capital Corp  [Mar 31 FY -> expect in June ZIP]
    "1578345": "MSDL",  # Morgan Stanley Direct Lending Fund
    "1951156": "NCDL",  # Nuveen Churchill Direct Lending Corp
    "1496099": "NMFC",  # New Mountain Finance Corporation
    "1655050": "OCSL",  # Oaktree Specialty Lending Corp  [Sep 30 FY -> expect in Dec ZIP]
    "1655051": "TSLX",  # Sixth Street Specialty Lending — CIK TO VERIFY (see note below)
    # NOTE: CIK 1552198 belongs to Whitehorse Finance, NOT TSLX.
    # Run: python extract_bdc_subset.py <zip> --debug  then grep sub.tsv for "sixth street"
    # to find the real TSLX CIK and update this map.
}

# Company name fragments for fuzzy matching when CIK is unknown/changed.
# These are regex patterns matched against the lowercase `name` column of sub.tsv.
_NAME_FRAGMENTS: dict[str, str] = {
    "ARCC":  "ares capital",
    "FSK":   "fs kkr",
    "BCSF":  r"benefit street|franklin bsp lending",
    "BXSL":  "blackstone secured lending",
    "CGBD":  r"tcg bdc|carlyle secured",
    "CSWC":  "capital southwest",
    "GBDC":  "golub capital",
    "GLAD":  "gladstone capital",
    "MSDL":  "morgan stanley direct lending",
    "NCDL":  r"nuveen churchill|ncdl",
    "NMFC":  "new mountain finance",
    "OCSL":  r"oaktree specialty lending|fifth street finance",
    "TSLX":  r"sixth street specialty|tpg specialty",
}

# ══════════════════════════════════════════════════════════════════════════════
# XBRL TAG → METRIC MAPPING
#
# Source file: datasets/num.tsv
# Key NUM columns (per readme §5.03):
#   adsh     — accession number (links to sub.tsv)
#   tag      — XBRL concept name  e.g. "NetAssetValuePerShare"
#   version  — taxonomy namespace  e.g. "us-gaap/2023" or filing adsh if custom
#   ddate    — period-end date (YYYYMMDD)
#   uom      — unit of measure (USD, shares, pure)
#   segments — XBRL axis=member pairs (empty string = top-level / consolidated)
#   dimn     — number of dimensions (0 = no segments = consolidated)
#   value    — numeric value (float, 4 decimal places)
#
# We filter to dimn=0 rows to get consolidated (not segment-level) figures.
#
# Tags may appear with or without namespace prefix. We store both forms so the
# script works regardless of how a specific filer tags their data.
# ══════════════════════════════════════════════════════════════════════════════

METRIC_TAGS: dict[str, list[str]] = {
    # ── NAV per share ─────────────────────────────────────────────────────────
    # Taxonomy: Closed-End Fund (cef)  |  iord: I (instant)  |  uom: USD/share
    "nav_per_share": [
        "NetAssetValuePerShare",
        "cef:NetAssetValuePerShare",
    ],

    # ── Net Investment Income (NII) per share ─────────────────────────────────
    # Actual tag used by BDCs (confirmed from live data):
    #   InvestmentCompanyInvestmentIncomeLossPerShare
    "nii_per_share": [
        "InvestmentCompanyInvestmentIncomeLossPerShare",
        "NetInvestmentIncomeLossPerShare",
        "cef:NetInvestmentIncomeLossPerShare",
    ],

    # ── NII total (fallback — divide by shares_outstanding in Sheets) ─────────
    "nii_total": [
        "InvestmentIncomeNet",
        "us-gaap:InvestmentIncomeNet",
        "NetInvestmentIncomeLoss",
        "cef:NetInvestmentIncomeLoss",
    ],

    # ── Dividends / distributions per share ───────────────────────────────────
    # Actual tag used by BDCs (confirmed from live data):
    #   InvestmentCompanyDistributionToShareholdersPerShare
    "dividends_per_share": [
        "InvestmentCompanyDistributionToShareholdersPerShare",
        "CommonStockDividendsPerShareDeclared",
        "us-gaap:CommonStockDividendsPerShareDeclared",
        "DistributionsPerShare",
        "cef:DistributionsPerShare",
        "CommonStockDividendsPerShareCashPaid",
        "us-gaap:CommonStockDividendsPerShareCashPaid",
    ],

    # ── Net Assets ────────────────────────────────────────────────────────────
    # Taxonomy: us-gaap  |  uom: USD
    # Denominator for Debt/Equity (BDC regulatory leverage).
    "net_assets": [
        "AssetsNet",
        "us-gaap:AssetsNet",
        "NetAssets",
        "us-gaap:NetAssets",
    ],

    # ── Total Debt / Borrowings ───────────────────────────────────────────────
    # Taxonomy: cef or us-gaap  |  uom: USD
    # Numerator for Debt/Equity. BDC regulatory limit is 1.0× (debt/equity).
    "total_debt": [
        "BorrowingsAggregateAmount",
        "cef:BorrowingsAggregateAmount",
        "DebtAndCapitalLeaseObligations",
        "us-gaap:DebtAndCapitalLeaseObligations",
        "LongTermDebt",
        "us-gaap:LongTermDebt",
    ],

    # ── Total Assets ──────────────────────────────────────────────────────────
    "total_assets": [
        "Assets",
        "us-gaap:Assets",
    ],

    # ── Shares Outstanding ────────────────────────────────────────────────────
    "shares_outstanding": [
        "CommonStockSharesOutstanding",
        "us-gaap:CommonStockSharesOutstanding",
        "SharesOutstanding",
        "us-gaap:SharesOutstanding",
    ],

    # ── Non-accrual investments at COST ───────────────────────────────────────
    # Taxonomy: cef  |  uom: USD
    "non_accrual_cost": [
        "InvestmentAtCostNonAccrualStatus",
        "cef:InvestmentAtCostNonAccrualStatus",
    ],

    # ── Non-accrual investments at FAIR VALUE ─────────────────────────────────
    "non_accrual_fv": [
        "InvestmentAtFairValueNonAccrualStatus",
        "cef:InvestmentAtFairValueNonAccrualStatus",
    ],

    # ── Total portfolio at COST ───────────────────────────────────────────────
    "total_portfolio_cost": [
        "InvestmentOwnedAtCost",
        "us-gaap:InvestmentOwnedAtCost",
    ],

    # ── Total portfolio at FAIR VALUE ─────────────────────────────────────────
    "total_portfolio_fv": [
        "InvestmentsFairValueDisclosure",
        "us-gaap:InvestmentsFairValueDisclosure",
        "InvestmentOwnedFairValue",
        "us-gaap:InvestmentOwnedFairValue",
    ],
}

# Keywords in the SOI "Investment Type Axis" column that identify first-lien loans.
# The SOI file (soi.tsv) is used for first-lien %, not num.tsv.
FIRST_LIEN_KEYWORDS = [
    "first lien", "first-lien", "senior secured first", "1st lien",
    "senior secured loan", "senior secured debt",
]


# ══════════════════════════════════════════════════════════════════════════════
# UTILITY FUNCTIONS
# ══════════════════════════════════════════════════════════════════════════════

def _norm_cols(df: pd.DataFrame) -> pd.DataFrame:
    """Lowercase and strip all column names."""
    df.columns = [c.strip().lower() for c in df.columns]
    return df


def _read_tsv_from_zip(zf: zipfile.ZipFile, member: str) -> pd.DataFrame:
    """Read a tab-delimited member from an open ZipFile."""
    with zf.open(member) as f:
        raw = f.read().decode("utf-8", errors="replace")
    df = pd.read_csv(io.StringIO(raw), sep="\t", dtype=str, low_memory=False)
    df = _norm_cols(df)
    print(f"  Loaded {member!r}: {len(df):,} rows × {len(df.columns)} cols")
    return df


def _find_member(zf: zipfile.ZipFile, pattern: str) -> str | None:
    """Return first ZIP member matching regex pattern (case-insensitive)."""
    rx = re.compile(pattern, re.IGNORECASE)
    for name in zf.namelist():
        if rx.search(name):
            return name
    return None


# ══════════════════════════════════════════════════════════════════════════════
# STEP 1 — Load ZIP
# ══════════════════════════════════════════════════════════════════════════════

def load_zip(zip_path: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Open the BDC ZIP and return (sub_df, num_df, soi_df).

    Per bdc_readme.pdf §3–4:
      - Main tables are in the 'datasets/' subfolder as .tsv files.
      - SOI is a separate .tsv at the root level (or alongside datasets/).
      - All files: UTF-8, tab-delimited, lowercase headers.
    """
    print(f"\n[1/5] Opening ZIP: {zip_path}")
    with zipfile.ZipFile(zip_path) as zf:
        members = zf.namelist()
        print(f"  ZIP members: {members}")

        # datasets/sub.tsv
        sub_member = _find_member(zf, r"datasets[/\\]sub\.tsv$")
        if not sub_member:
            sub_member = _find_member(zf, r"sub\.tsv$")
        # datasets/num.tsv
        num_member = _find_member(zf, r"datasets[/\\]num\.tsv$")
        if not num_member:
            num_member = _find_member(zf, r"num\.tsv$")
        # soi.tsv (separate from datasets/)
        soi_member = _find_member(zf, r"soi\.tsv$")

        if not sub_member:
            raise FileNotFoundError(
                "sub.tsv not found in ZIP.\n"
                f"  ZIP contains: {members}\n"
                "  Expected: datasets/sub.tsv (per bdc_readme.pdf §3)"
            )
        if not num_member:
            raise FileNotFoundError(
                "num.tsv not found in ZIP.\n"
                f"  ZIP contains: {members}\n"
                "  Expected: datasets/num.tsv (per bdc_readme.pdf §3)"
            )

        sub_df = _read_tsv_from_zip(zf, sub_member)
        num_df = _read_tsv_from_zip(zf, num_member)
        soi_df = _read_tsv_from_zip(zf, soi_member) if soi_member else pd.DataFrame()

    if soi_df.empty:
        print("  NOTE: soi.tsv not found — first_lien_pct_fv will be blank.")

    return sub_df, num_df, soi_df


# ══════════════════════════════════════════════════════════════════════════════
# STEP 2 — Identify target BDC filings in sub.tsv
# ══════════════════════════════════════════════════════════════════════════════

def find_bdc_filings(sub_df: pd.DataFrame) -> pd.DataFrame:
    """
    Filter sub_df to rows belonging to the target BDC universe.

    SUB table has no ticker column (per readme §5.01). Match strategy:
      1. CIK column matches CIK_TO_TICKER.
      2. name column contains a known company-name fragment.
    """
    if "cik" in sub_df.columns:
        sub_df["cik"] = sub_df["cik"].str.strip().str.lstrip("0")

    mask = pd.Series(False, index=sub_df.index)

    # CIK match
    if "cik" in sub_df.columns:
        mask |= sub_df["cik"].isin(CIK_TO_TICKER)

    # Name fragment match
    if "name" in sub_df.columns:
        name_lower = sub_df["name"].str.lower().fillna("")
        for fragment in _NAME_FRAGMENTS.values():
            mask |= name_lower.str.contains(fragment, regex=True)

    filtered = sub_df[mask].copy()

    # Assign ticker from CIK map
    filtered["ticker"] = pd.NA
    if "cik" in filtered.columns:
        filtered["ticker"] = filtered["cik"].map(CIK_TO_TICKER)

    # Fill remaining blanks via name fragments
    if "name" in filtered.columns:
        name_lower = filtered["name"].str.lower().fillna("")
        for ticker, fragment in _NAME_FRAGMENTS.items():
            still_blank = filtered["ticker"].isna()
            hits = still_blank & name_lower.str.contains(fragment, regex=True)
            filtered.loc[hits, "ticker"] = ticker

    keep = [c for c in ["adsh", "cik", "ticker", "name", "period", "fy", "fp",
                         "form", "filed", "instance"]
            if c in filtered.columns]
    filtered = filtered[keep].drop_duplicates(subset=["adsh"])

    print(f"\n[2/5] Target BDC filings found in sub.tsv: {len(filtered)} rows")
    if "ticker" in filtered.columns:
        print("  Per-ticker count:", filtered["ticker"].value_counts().to_dict())
    return filtered


# ══════════════════════════════════════════════════════════════════════════════
# STEP 3 — Extract XBRL metrics from num.tsv
# ══════════════════════════════════════════════════════════════════════════════

def extract_metrics(
    num_df: pd.DataFrame,
    target_adsh: set[str],
) -> pd.DataFrame:
    """
    Filter num_df to target filings, map tags to metric names, and pivot
    to wide format (one row per adsh × ddate, one column per metric).

    NUM table columns (per readme §5.03):
        adsh     — accession number
        tag      — XBRL concept name (no namespace prefix in this table)
        version  — taxonomy namespace URI or adsh for custom tags
        ddate    — period-end date (YYYYMMDD)
        uom      — unit of measure (USD, shares, pure)
        segments — axis=member pairs; empty = consolidated top-level
        dimn     — number of dimensions (0 = consolidated, preferred)
        value    — numeric value
        footnote — optional footnote

    We use dimn=0 to select consolidated (non-segment) rows.
    """
    num_df = num_df[num_df["adsh"].isin(target_adsh)].copy()
    print(f"\n[3/5] num.tsv rows for target filings: {len(num_df):,}")

    if num_df.empty:
        print("  WARNING: No rows matched. Verify accession numbers align between "
              "sub.tsv and num.tsv.")
        return pd.DataFrame()

    # Prefer consolidated rows (dimn=0 means no XBRL segment dimensions)
    if "dimn" in num_df.columns:
        consolidated = num_df[num_df["dimn"].astype(str) == "0"]
        if not consolidated.empty:
            num_df = consolidated
            print(f"  After keeping dimn=0 (consolidated): {len(num_df):,} rows")

    # Build tag → metric lookup
    # The `tag` column in num.tsv does NOT include namespace prefixes per the readme,
    # but some filers may include them; we handle both forms.
    tag_to_metric: dict[str, str] = {}
    for metric, candidates in METRIC_TAGS.items():
        for c in candidates:
            tag_to_metric[c] = metric                   # full: "cef:NavPerShare"
            tag_to_metric[c.split(":")[-1]] = metric    # short: "NavPerShare"

    num_df["metric"] = num_df["tag"].str.strip().map(tag_to_metric).fillna(
        num_df["tag"].str.strip().str.split(":").str[-1].map(tag_to_metric)
    )

    relevant = num_df[num_df["metric"].notna()].copy()
    print(f"  Rows matching a target metric: {len(relevant):,}")

    if relevant.empty:
        print("  WARNING: No metrics matched. Run --debug to see the actual tags "
              "in num.tsv and compare against METRIC_TAGS in this script.")
        return pd.DataFrame()

    relevant["value"] = pd.to_numeric(relevant["value"], errors="coerce")

    # Keep one value per (adsh, metric, ddate) — prefer the row with the
    # largest absolute value when duplicates exist (e.g. multiple share classes).
    group_keys = [c for c in ["adsh", "metric", "ddate"] if c in relevant.columns]
    relevant = (
        relevant.assign(_abs=relevant["value"].abs())
        .sort_values("_abs", ascending=False)
        .drop(columns="_abs")
        .drop_duplicates(subset=group_keys, keep="first")
    )

    # Pivot to wide
    idx = [c for c in ["adsh", "ddate"] if c in relevant.columns]
    wide = relevant.pivot_table(
        index=idx, columns="metric", values="value", aggfunc="first"
    ).reset_index()
    wide.columns.name = None

    return wide


# ══════════════════════════════════════════════════════════════════════════════
# STEP 4 — Extract first-lien % from soi.tsv
# ══════════════════════════════════════════════════════════════════════════════

def extract_first_lien(soi_df: pd.DataFrame, target_ciks: set[str]) -> pd.DataFrame:
    """
    Compute first-lien % of portfolio FV per BDC from the SOI table.

    SOI columns (per readme §5.08):
        adsh, cik, name, ddate, form, filed, period, inlineurl, cstm,
        Industry Sector Axis, Investment Identifier Axis,
        Investment Issuer Affiliation Axis, Investment Type Axis,
        Investment Interest Rate, Investment Basis Spread Variable Rate,
        Investment Maturity Date, Investment Owned Balance Principal Amount,
        Investment Owned Cost, Investment Owned Fair Value,
        Investment Owned Net Assets Percentage

    Strategy:
      1. Filter to target CIKs.
      2. Identify first-lien rows by matching "Investment Type Axis" against
         FIRST_LIEN_KEYWORDS.
      3. Sum "Investment Owned Fair Value" for first-lien and total rows.
      4. Compute first_lien_pct_fv = first_lien_fv / total_portfolio_fv × 100.

    Returns a DataFrame with columns: adsh, first_lien_fv, first_lien_pct_fv.
    """
    if soi_df.empty:
        return pd.DataFrame()

    # Normalise column names (spaces → underscores for easier access)
    soi_df = soi_df.copy()
    soi_df.columns = [c.strip().lower().replace(" ", "_").replace(",", "") for c in soi_df.columns]

    if "cik" in soi_df.columns:
        soi_df["cik"] = soi_df["cik"].astype(str).str.strip().str.lstrip("0")
        soi_df = soi_df[soi_df["cik"].isin(target_ciks)]

    print(f"\n[4/5] SOI rows for target BDCs: {len(soi_df):,}")
    if soi_df.empty:
        return pd.DataFrame()

    # Identify the fair value column (name may vary slightly)
    fv_col = next(
        (c for c in soi_df.columns if "fair_value" in c and "investment" in c), None
    )
    type_col = next(
        (c for c in soi_df.columns if "investment_type" in c or "type_axis" in c), None
    )

    if not fv_col:
        print("  NOTE: 'Investment Owned Fair Value' column not found in SOI. "
              "first_lien_pct_fv will be blank.")
        return pd.DataFrame()

    soi_df[fv_col] = pd.to_numeric(soi_df[fv_col], errors="coerce")

    # Total portfolio FV per adsh
    total_fv = soi_df.groupby("adsh")[fv_col].sum().rename("soi_total_fv")

    # First-lien rows
    first_lien_fv = pd.Series(0.0, index=total_fv.index, name="first_lien_fv")
    if type_col:
        type_lower = soi_df[type_col].str.lower().fillna("")
        fl_mask = pd.Series(False, index=soi_df.index)
        for kw in FIRST_LIEN_KEYWORDS:
            fl_mask |= type_lower.str.contains(kw, regex=False)
        first_lien_fv = (
            soi_df[fl_mask].groupby("adsh")[fv_col].sum().rename("first_lien_fv")
        )
    else:
        print("  NOTE: 'Investment Type Axis' column not found in SOI. "
              "first_lien_pct_fv will be blank.")

    result = pd.concat([total_fv, first_lien_fv], axis=1).reset_index()
    result["first_lien_pct_fv"] = (
        result["first_lien_fv"] / result["soi_total_fv"] * 100
    ).round(2)

    return result[["adsh", "first_lien_fv", "first_lien_pct_fv"]]


# ══════════════════════════════════════════════════════════════════════════════
# STEP 5 — Build final output
# ══════════════════════════════════════════════════════════════════════════════

def build_output(
    sub_filtered: pd.DataFrame,
    metrics_wide: pd.DataFrame,
    first_lien_df: pd.DataFrame,
) -> pd.DataFrame:
    """
    Join metadata + metrics + first-lien data and compute derived columns.

    Derived columns:
        debt_to_equity       = total_debt / net_assets
        dividend_coverage    = nii_per_share / dividends_per_share
        non_accrual_pct_cost = non_accrual_cost / total_portfolio_cost × 100
        non_accrual_pct_fv   = non_accrual_fv   / total_portfolio_fv   × 100
    """
    merged = sub_filtered.copy()

    if not metrics_wide.empty:
        merged = merged.merge(metrics_wide, on="adsh", how="left")

    if not first_lien_df.empty:
        merged = merged.merge(first_lien_df, on="adsh", how="left")

    def num(col: str) -> pd.Series:
        return pd.to_numeric(merged.get(col, pd.Series(dtype=float)), errors="coerce")

    if "total_debt" in merged.columns and "net_assets" in merged.columns:
        merged["debt_to_equity"] = (num("total_debt") / num("net_assets")).round(4)

    if "nii_per_share" in merged.columns and "dividends_per_share" in merged.columns:
        merged["dividend_coverage"] = (
            num("nii_per_share") / num("dividends_per_share")
        ).round(4)

    if "non_accrual_cost" in merged.columns and "total_portfolio_cost" in merged.columns:
        merged["non_accrual_pct_cost"] = (
            num("non_accrual_cost") / num("total_portfolio_cost") * 100
        ).round(2)

    if "non_accrual_fv" in merged.columns and "total_portfolio_fv" in merged.columns:
        merged["non_accrual_pct_fv"] = (
            num("non_accrual_fv") / num("total_portfolio_fv") * 100
        ).round(2)

    # Column ordering
    priority = [
        "ticker", "cik", "name", "period", "ddate", "fy", "fp", "form", "adsh",
        "nav_per_share", "nii_per_share", "dividends_per_share",
        "dividend_coverage", "debt_to_equity",
        "net_assets", "total_debt", "total_assets", "shares_outstanding",
        "non_accrual_pct_cost", "non_accrual_pct_fv",
        "non_accrual_cost",     "non_accrual_fv",
        "total_portfolio_cost", "total_portfolio_fv",
        "first_lien_pct_fv", "first_lien_fv",
        "nii_total", "filed", "instance",
    ]
    ordered   = [c for c in priority if c in merged.columns]
    remainder = [c for c in merged.columns if c not in ordered]
    merged    = merged[ordered + remainder]

    sort_by = [c for c in ["ticker", "ddate"] if c in merged.columns]
    if sort_by:
        merged = merged.sort_values(sort_by).reset_index(drop=True)

    return merged


# ══════════════════════════════════════════════════════════════════════════════
# SUMMARY + DEBUG
# ══════════════════════════════════════════════════════════════════════════════

def print_summary(df: pd.DataFrame) -> None:
    cols = [c for c in [
        "ticker", "ddate", "nav_per_share", "nii_per_share",
        "dividends_per_share", "dividend_coverage", "debt_to_equity",
        "non_accrual_pct_fv", "first_lien_pct_fv",
    ] if c in df.columns]

    if "ticker" not in df.columns:
        return

    latest = (
        df.sort_values([c for c in ["ticker", "ddate"] if c in df.columns])
          .drop_duplicates(subset=["ticker"], keep="last")
    )

    print("\n" + "=" * 90)
    print("  SUMMARY - Most Recent Period per BDC")
    print("=" * 90)
    print(latest[cols].to_string(index=False, na_rep="-"))
    print("=" * 90)


def _debug_tags(num_df: pd.DataFrame, n: int = 60) -> None:
    if "tag" not in num_df.columns:
        print(f"DEBUG: columns in num.tsv: {list(num_df.columns)}")
        return
    all_tags = sorted(num_df["tag"].dropna().unique())
    print(f"\nDEBUG: {len(all_tags)} unique tags. Showing first {n}:")
    for t in all_tags[:n]:
        print(f"    {t}")
    if len(all_tags) > n:
        print(f"    … and {len(all_tags) - n} more")


# ══════════════════════════════════════════════════════════════════════════════
# ENTRY POINT
# ══════════════════════════════════════════════════════════════════════════════

def _period_from_name(zip_path: str) -> str:
    m = re.search(r"(\d{4})_(\d{2})", Path(zip_path).name)
    return f"{m.group(1)}_{m.group(2)}" if m else "unknown"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Extract BDC metrics from an SEC monthly BDC Data Set ZIP.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("zip_file", help="Path to the SEC BDC ZIP file")
    parser.add_argument("--out",     metavar="CSV",
                        help="Output CSV path (default: bdc_subset_YYYY_MM.csv)")
    parser.add_argument("--summary", action="store_true",
                        help="Print per-BDC summary table to the console")
    parser.add_argument("--debug",   action="store_true",
                        help="Print all tag names from num.tsv for troubleshooting")
    args = parser.parse_args()

    if not Path(args.zip_file).exists():
        sys.exit(f"ERROR: File not found — {args.zip_file}")

    period   = _period_from_name(args.zip_file)
    out_path = args.out or f"bdc_subset_{period}.csv"

    # Pipeline
    sub_df, num_df, soi_df = load_zip(args.zip_file)

    if args.debug:
        _debug_tags(num_df)

    sub_filtered = find_bdc_filings(sub_df)
    if sub_filtered.empty:
        sys.exit(
            "ERROR: No BDC filings matched in sub.tsv.\n"
            "  1. Run with --debug to inspect tag and column names.\n"
            "  2. Verify CIK_TO_TICKER against the actual cik column in sub.tsv.\n"
            "  3. Confirm the ZIP contains datasets/sub.tsv and datasets/num.tsv."
        )

    target_adsh = set(sub_filtered["adsh"].dropna())
    target_ciks = set(sub_filtered["cik"].dropna()) if "cik" in sub_filtered.columns else set()

    metrics_wide  = extract_metrics(num_df, target_adsh)
    first_lien_df = extract_first_lien(soi_df, target_ciks)
    output_df     = build_output(sub_filtered, metrics_wide, first_lien_df)

    output_df.to_csv(out_path, index=False)
    print(f"\n[5/5] CSV written -> {out_path}")
    print(f"       {len(output_df)} rows × {len(output_df.columns)} columns")

    print_summary(output_df)


if __name__ == "__main__":
    main()
