#!/usr/bin/env python3
"""
Aggregate an RCXS Respondent Level Data file (Rail Data Marketplace) into rcxs_csat.js,
the small file the dashboard header reads.

CSAT = weighted % of respondents satisfied with their journey overall
       (top-two box: "very satisfied" + "fairly satisfied"), over valid answers only
       (blank / don't know / not applicable are excluded from the base).

RDM publishes one CSV per rail period (rcxs_202627_08.csv = P8 2026/27), so by default the whole
file is one period and the header label comes from the file name.

Usage:
  python3 rcxs_aggregate.py rcxs_202627_08.csv
  python3 rcxs_aggregate.py RCXS_file.xlsx --sat-col Q_OVERALL --weight-col WEIGHT --period-col RAIL_PERIOD
  python3 rcxs_aggregate.py RCXS_file.csv --list-columns      # see what's in the file first

Defaults match the RDM file layout (checked against rcxs_202627_08.csv, Dec 2026):
  sat_overall  text answers "Very Satisfied" ... "Very Dissatisfied", plus "Dont Know" (excluded)
  weighting    the RCXS journey weight (not _SL_base_weight)
  _rail_period / _rail_year  used for the header label, e.g. "P8 2026/27"
If RDM renames columns, override with the flags; --list-columns shows what's in a file.
"""
import argparse
import datetime as dt
import json
import re
import sys

import pandas as pd

SAT_HINTS = ["sat_overall", "overall_sat", "overall satisfaction", "satisf"]
WEIGHT_HINTS = ["weighting", "weight", "wgt"]
PERIOD_HINTS = ["rail_period", "railperiod", "period"]
SATISFIED_TEXT = {"very satisfied", "fairly satisfied", "satisfied"}
# RCXS operator name (_toc_name) -> dashboard TOC name (the RTOTM API "desc", as used in TOC_MAP).
# Several RCXS brands roll up into one dashboard card. Open-access operators (Grand Central,
# Hull Trains, Lumo, Heathrow Express) have no card, so they appear only in the national figure.
RCXS_TO_DASHBOARD = {
    "Avanti West Coast": "Avanti West Coast",
    "Chiltern Railways": "Chiltern",
    "Cross Country": "CrossCountry",
    "East Midlands Railway": "East Midlands Railway",
    "Elizabeth Line": "Elizabeth line",
    "GWR": "Great Western Railway",
    "Gatwick Express": "Greater Thameslink Railway",
    "Great Northern": "Greater Thameslink Railway",
    "Southern": "Greater Thameslink Railway",
    "Thameslink": "Greater Thameslink Railway",
    "Greater Anglia": "Greater Anglia",
    "Stansted Express": "Greater Anglia",
    "LNER": "London North Eastern Railway",
    "London Northwestern Railway": "West Midlands Trains",
    "West Midlands Railway": "West Midlands Trains",
    "London Overground": "London Overground",
    "Merseyrail": "Merseyrail",
    "Northern": "Northern Trains",
    "ScotRail": "ScotRail",
    "South Western Railway": "South Western Railway",
    "Southeastern": "Southeastern",
    "TransPennine Express": "TransPennine Trains",
    "Transport for Wales": "Transport for Wales",
    "c2c": "c2c",
}
OPEN_ACCESS = {"Grand Central", "Hull Trains", "Lumo", "Heathrow Express"}
MIN_BASE = 100  # below this many valid answers a TOC figure is flagged as low base

VALID_TEXT = SATISFIED_TEXT | {
    "neither satisfied nor dissatisfied", "neither", "fairly dissatisfied",
    "very dissatisfied", "dissatisfied",
}


def label_from_name(path):
    m = re.search(r"rcxs_(\d{4})(\d{2})[._](\d{2})", path)
    if not m:
        return None
    start, end, per = m.groups()
    return f"P{int(per)} {start}/{end}"


def label_from_cols(d):
    if {"_rail_period", "_rail_year"} <= set(d.columns):
        pairs = d[["_rail_period", "_rail_year"]].drop_duplicates()
        if len(pairs) == 1:
            per, yr = pairs.iloc[0]
            return f"P{int(per)} {yr}"
    return None


def find_col(cols, hints, label, required=True):
    low = {c: re.sub(r"\s+", " ", str(c).lower()) for c in cols}
    for h in hints:
        hits = [c for c, l in low.items() if h in l]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            sys.exit(f"Several possible {label} columns {hits}: pick one with --{label}-col")
    if not required:
        return None
    sys.exit(f"No {label} column found: pass --{label}-col (use --list-columns to see the file)")


def read(path):
    if path.lower().endswith((".xlsx", ".xls")):
        return pd.read_excel(path)
    return pd.read_csv(path, low_memory=False)


def satisfied_mask(s, scale_max, top_codes):
    """Return (valid, satisfied) boolean Series for text labels or a numeric 1..N scale."""
    num = pd.to_numeric(s, errors="coerce")
    if num.notna().mean() > 0.5:  # numeric coding
        valid = num.between(1, scale_max)
        sat = num.isin(top_codes)
        return valid, sat & valid
    txt = s.astype(str).str.strip().str.lower()
    valid = txt.isin(VALID_TEXT)
    return valid, txt.isin(SATISFIED_TEXT) & valid


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--sat-col", default="sat_overall")
    ap.add_argument("--weight-col", default="weighting")
    ap.add_argument("--period-col")
    ap.add_argument("--period", help="Which period value to report (default: the latest in the file)")
    ap.add_argument("--period-label", help='Label for the header, e.g. "P8 2026/27"')
    ap.add_argument("--scale-max", type=int, default=5, help="Numeric scale size (default 5)")
    ap.add_argument("--top-codes", default="4,5",
                    help="Numeric codes that count as satisfied (default 4,5 = top two of a 1-5 scale)")
    ap.add_argument("--toc-col", default="_toc_name")
    ap.add_argument("--out", default="rcxs_csat.js")
    ap.add_argument("--list-columns", action="store_true")
    a = ap.parse_args()

    df = read(a.file)
    if a.list_columns:
        for c in df.columns:
            sample = df[c].dropna().astype(str).unique()[:5]
            print(f"{c!s:40}  {', '.join(sample)}")
        return

    sat_col = a.sat_col if a.sat_col in df.columns else find_col(df.columns, SAT_HINTS, "sat")
    w_col = a.weight_col if a.weight_col in df.columns else find_col(df.columns, WEIGHT_HINTS, "weight")
    p_col = a.period_col or (find_col(df.columns, PERIOD_HINTS, "period", required=False) if a.period else None)
    print(f"Using satisfaction='{sat_col}', weight='{w_col}', period='{p_col or '(whole file)'}'")

    if p_col:
        period = a.period or sorted(df[p_col].dropna().astype(str).unique())[-1]
        d = df[df[p_col].astype(str) == str(period)]
        if d.empty:
            sys.exit(f"No rows for period {period}")
    else:
        period, d = None, df

    w = pd.to_numeric(d[w_col], errors="coerce").fillna(0)
    top = [int(x) for x in a.top_codes.split(",")]
    valid, sat = satisfied_mask(d[sat_col], a.scale_max, top)

    base_w = w[valid].sum()
    if base_w <= 0:
        sys.exit("No weighted valid answers: check --sat-col, --weight-col and the answer coding")
    pct = round(float(w[sat].sum() / base_w * 100), 1)
    n = int(valid.sum())

    def summarise(mask):
        bw = w[valid & mask].sum()
        if bw <= 0:
            return None
        k = int((valid & mask).sum())
        return {"pct": round(float(w[sat & mask].sum() / bw * 100), 1), "n": k, "lowBase": k < MIN_BASE}

    tocs, operators = {}, {}
    if a.toc_col in d.columns:
        names = d[a.toc_col].astype(str).str.strip()
        unknown = sorted(set(names.unique()) - set(RCXS_TO_DASHBOARD) - OPEN_ACCESS)
        if unknown:
            print(f"WARNING: RCXS operators not mapped to a dashboard TOC (national figure only): {unknown}")
        for op in sorted(names.unique()):
            r = summarise(names == op)
            if r:
                operators[op] = r
        dash = names.map(RCXS_TO_DASHBOARD)
        for toc in sorted(dash.dropna().unique()):
            r = summarise(dash == toc)
            if r:
                tocs[toc] = r
    else:
        print(f"No '{a.toc_col}' column: national figure only")

    out = {
        "satisfiedPct": pct,
        "period": a.period_label or label_from_cols(d) or label_from_name(a.file) or (str(period) if period else None),
        "respondents": n,
        "generated": dt.date.today().isoformat(),
        "tocs": tocs,            # keyed by dashboard TOC name, brands rolled up
        "operators": operators,  # keyed by RCXS operator name, for deep-dive pages
    }
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("// Generated by rcxs_aggregate.py. Weighted RCXS overall satisfaction (top-two box).\n")
        f.write("window.RCXS_CSAT = " + json.dumps(out, indent=2) + ";\n")
    print(f"{out['period']}: {pct}% satisfied (weighted, n={n:,}) -> {a.out}")
    for toc, r in sorted(tocs.items(), key=lambda kv: -kv[1]["pct"]):
        flag = "  (low base)" if r["lowBase"] else ""
        print(f"  {toc:32} {r['pct']:5.1f}%  n={r['n']:,}{flag}")


if __name__ == "__main__":
    main()
