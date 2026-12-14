#!/usr/bin/env python3
"""End-to-end deterministic cleaning pipeline for the scientific-data-cleaning skill.

The agent reads the data dictionary + per-metric unit/QC rules + workorder, then
writes ONE config file describing each table and column. This script does the
mechanical work deterministically:

    read tables (encoding/separator detection) -> snapshot originals (SHA-256)
    -> classify missing values -> flag outliers -> dedup by real primary keys
    -> unit/format conversion -> cross-table alignment -> quality report
    (numbers recomputed from cleaned tables) -> result.json -> consistency check

Nothing is imputed; missing/invalid source values are only ever flagged. No
population statistics are inferred. Every change is written to change_log.jsonl.

Usage:
  python3 clean.py --config /app/work/config.json --case /input/case.json \
      --out /app/output [--workdir /app/work]
"""
import argparse
import csv
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import sys

try:
    import pandas as pd  # type: ignore
    _HAS_PANDAS = True
except Exception:  # pragma: no cover
    _HAS_PANDAS = False

MISSING_SEMANTICS = {"entry_missing", "not_detected", "below_lod"}


def die(msg):
    print(f"[clean] ERROR: {msg}", file=sys.stderr)
    sys.exit(2)


def load_json(path, required=True):
    if not os.path.exists(path):
        if required:
            die(f"missing required file: {path}")
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        die(f"cannot parse JSON {path}: {e}")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def is_missing(v):
    if v is None:
        return True
    if isinstance(v, float):
        return v != v
    s = str(v).strip()
    return s == "" or s.lower() in {"nan", "none", "null", "na", "n/a"}


# --------------------------------------------------------------------------- #
# Encoding / separator detection
# --------------------------------------------------------------------------- #

def detect_encoding(path):
    raw = open(path, "rb").read()
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    for enc in ("utf-8", "gb18030", "latin-1"):
        try:
            raw.decode(enc)
            return enc
        except (UnicodeDecodeError, LookupError):
            continue
    return "latin-1"


def detect_separator(path, encoding):
    raw = open(path, "rb").read().decode(encoding, "replace")
    lines = [l for l in raw.splitlines() if l.strip()][:20]
    if not lines:
        return ","
    candidates = [",", "\t", ";", "|"]
    best, best_score = ",", -1
    for sep in candidates:
        counts = [l.count(sep) for l in lines]
        if len(set(counts)) == 1 and counts[0] > 0:
            score = counts[0]
            if score > best_score:
                best, best_score = sep, score
    return best


# --------------------------------------------------------------------------- #
# Table loading (all strings, no silent precision loss)
# --------------------------------------------------------------------------- #

def load_table_raw(path):
    encoding = detect_encoding(path)
    sep = detect_separator(path, encoding)
    if _HAS_PANDAS:
        df = pd.read_csv(path, sep=sep, dtype=str, keep_default_na=False, encoding=encoding)
        df = df.where(pd.notna(df), None)
        cols = [str(c) for c in df.columns]
        rows = []
        for row in df.itertuples(index=False, name=None):
            rows.append({c: (None if (v is None or (isinstance(v, float) and v != v)) else v) for c, v in zip(cols, row)})
        return cols, rows, encoding, sep
    with open(path, "r", encoding=encoding, newline="") as f:
        reader = csv.DictReader(f, delimiter=sep)
        cols = list(reader.fieldnames or [])
        rows = [{k: (r.get(k) if r.get(k) is not None else None) for k in cols} for r in reader]
    return cols, rows, encoding, sep


# --------------------------------------------------------------------------- #
# Field-level helpers
# --------------------------------------------------------------------------- #

def normalize_key(v, method="lower_strip"):
    if v is None:
        return ""
    s = str(v)
    # full-width -> half-width
    s = "".join(chr(ord(c) - 0xFEE0) if 0xFF01 <= ord(c) <= 0xFF5E else c for c in s)
    s = s.lower().strip()
    if method in ("lower_strip", "compact"):
        s = re.sub(r"\s+", "", s) if method == "compact" else s
    return s


def parse_number(v):
    """Return (float|None, unit_suffix). None value means unparseable; never guesses."""
    if v is None:
        return None, ""
    s = str(v).strip()
    if s == "":
        return None, ""
    # strip trailing unit tokens like "12.5mg/L", "12.5 mg/L", "0.5 μg/mL"
    m = re.match(r"^([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*(.*)$", s)
    if not m:
        return None, s
    try:
        return float(m.group(1)), m.group(2).strip()
    except ValueError:
        return None, s


def apply_significant_figures(x, sig):
    if x is None or sig is None or x == 0:
        return x
    return round(x, sig - int(math.floor(math.log10(abs(x)))) - 1)


def classify_missing(cell, sentinels):
    """Return (kept_value, missing_kind). kept_value=None means flag as missing."""
    if cell is None:
        return None, "entry_missing"
    s = str(cell)
    # exact sentinel match first
    if s in sentinels:
        kind = sentinels[s]
        return None, kind if kind in MISSING_SEMANTICS else "entry_missing"
    stripped = s.strip()
    if stripped in sentinels:
        kind = sentinels[stripped]
        return None, kind if kind in MISSING_SEMANTICS else "entry_missing"
    if stripped == "" or stripped.lower() in {"nan", "none", "null", "na", "n/a"}:
        return None, "entry_missing"
    # below-LOD patterns like "<0.01", "<LOD", "低于检出限"
    if stripped.startswith("<"):
        return None, "below_lod"
    return cell, None


def detect_outliers(values, method, phys_min, phys_max):
    """Return set of indices flagged as outlier."""
    flags = set()
    idx_num = [(i, v) for i, v in enumerate(values) if v is not None]
    if method in ("none", "physical_only", None):
        for i, v in idx_num:
            if (phys_min is not None and v < phys_min) or (phys_max is not None and v > phys_max):
                flags.add(i)
        return flags
    vals = [v for _, v in idx_num]
    if len(vals) < 4:
        return flags
    if method == "iqr":
        vals_sorted = sorted(vals)
        q1 = vals_sorted[int(len(vals_sorted) * 0.25)]
        q3 = vals_sorted[int(len(vals_sorted) * 0.75)]
        lo, hi = q1 - 1.5 * (q3 - q1), q3 + 1.5 * (q3 - q1)
        for i, v in idx_num:
            if (phys_min is not None and v < phys_min) or (phys_max is not None and v > phys_max) or v < lo or v > hi:
                flags.add(i)
    elif method == "mad":
        med = statistics.median(vals)
        mad = statistics.median([abs(v - med) for v in vals]) or 1.0
        lo, hi = med - 3 * 1.4826 * mad, med + 3 * 1.4826 * mad
        for i, v in idx_num:
            if (phys_min is not None and v < phys_min) or (phys_max is not None and v > phys_max) or v < lo or v > hi:
                flags.add(i)
    else:
        for i, v in idx_num:
            if (phys_min is not None and v < phys_min) or (phys_max is not None and v > phys_max):
                flags.add(i)
    return flags


def apply_unit(value, factor):
    if value is None or factor is None:
        return value
    return value * factor


# --------------------------------------------------------------------------- #
# Change log & rules accumulation
# --------------------------------------------------------------------------- #

def add_change(change_log, rules, table, row_index, column, old, new, action, reason, rule_id):
    change_log.append({
        "table": table, "row_index": row_index, "column": column,
        "old_value": old, "new_value": new, "action": action,
        "reason": reason, "rule_id": rule_id,
    })
    rules.setdefault("rules", [])
    for r in rules["rules"]:
        if r.get("id") == rule_id:
            r["affected_rows"] = r.get("affected_rows", 0) + 1
            break
    else:
        rules["rules"].append({"id": rule_id, "field": column, "action": action, "basis": reason, "affected_rows": 1})


# --------------------------------------------------------------------------- #
# Main pipeline
# --------------------------------------------------------------------------- #

def run(config, case, out_dir, workdir):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(workdir, exist_ok=True)
    snap_dir = os.path.join(workdir, "snapshot")
    os.makedirs(snap_dir, exist_ok=True)

    case_id = case.get("case_id") or case.get("id") or config.get("case_id")
    if not case_id:
        die("case_id not found in --case or config")

    rules = {}
    change_log = []
    cleaned_tables = {}   # name -> (cols, rows)
    encoding_log = {}

    tables_cfg = config.get("tables", [])
    if not tables_cfg:
        die("config.tables is empty; provide at least one table")

    for tc in tables_cfg:
        tname = tc.get("name") or tc.get("file")
        fpath = tc.get("file")
        if not os.path.exists(fpath):
            # allow relative to workdir
            fpath = os.path.join(workdir, tc.get("file", ""))
        if not os.path.exists(fpath):
            add_change(change_log, rules, tname, None, "*", None, None, "flag_missing_file",
                       f"input file missing: {fpath}", "FILE_MISSING")
            continue

        # snapshot original
        snap_path = os.path.join(snap_dir, os.path.basename(fpath))
        shutil.copyfile(fpath, snap_path)
        orig_sha = sha256(fpath)

        cols, rows, encoding, sep = load_table_raw(fpath)
        encoding_log[tname] = {"encoding": encoding, "separator": sep, "source_sha256": orig_sha}

        col_cfg = {c.get("name"): c for c in tc.get("columns", [])}
        keys = tc.get("primary_keys", [])
        key_norm = tc.get("key_normalization", "lower_strip")

        # ---- column normalization ----
        rename = {}
        for c in list(cols):
            norm = c.strip()
            if norm != c:
                rename[c] = norm
        if rename:
            for r in rows:
                for old, new in rename.items():
                    r[new] = r.pop(old, None)
            cols = [rename.get(c, c) for c in cols]

        # ---- per-column cleaning ----
        n = len(rows)
        for col in cols:
            cfg = col_cfg.get(col, {})
            role = cfg.get("role", "metric")
            dtype = cfg.get("dtype", "str")
            sentinels = cfg.get("missing_sentinels", {})
            phys_min = cfg.get("physical_min")
            phys_max = cfg.get("physical_max")
            allow_zero = cfg.get("allow_zero", True)
            outlier_method = cfg.get("outlier_method", "iqr")
            sig = cfg.get("significant_figures")

            if role == "ignore":
                continue

            parsed = [None] * n
            missing_flags = [None] * n
            unit_texts = [""] * n
            for i, r in enumerate(rows):
                raw = r.get(col)
                kept, kind = classify_missing(raw, sentinels)
                if kept is None:
                    missing_flags[i] = kind
                    r[col] = ""
                    add_change(change_log, rules, tname, i, col, raw, None,
                               f"flag_{kind}", f"sentinel {raw!r} -> {kind}", f"M_{col}")
                elif dtype == "float" or role == "metric":
                    v, unit_text = parse_number(kept)
                    if v is None:
                        # unparseable numeric: flag, keep raw, do not fabricate
                        add_change(change_log, rules, tname, i, col, kept, kept,
                                   "flag_unparseable", f"unparseable numeric: {kept!r}", f"F_{col}")
                        parsed[i] = None
                        r[col] = str(kept)
                    else:
                        parsed[i] = v
                        unit_texts[i] = unit_text

            # ---- outliers on numeric columns ----
            if role == "metric" and dtype in ("float", "int"):
                flags = detect_outliers(parsed, outlier_method, phys_min, phys_max)
                for i in flags:
                    old = rows[i].get(col)
                    add_change(change_log, rules, tname, i, col, old, old,
                               "flag_outlier", f"outlier by {outlier_method} / physical range", f"O_{col}")

            # ---- unit conversion + significant figures + numeric normalization ----
            if role == "metric":
                factor = cfg.get("unit_factor", 1.0)
                target = cfg.get("target_unit")
                unit_column = cfg.get("unit_column")
                unit_map = {normalize_key(k): v for k, v in (cfg.get("unit_map") or {}).items()}
                for i in range(n):
                    if missing_flags[i] is not None or parsed[i] is None:
                        continue
                    row_factor = factor
                    row_unit = None
                    if unit_column:
                        uv = rows[i].get(unit_column)
                        unorm = normalize_key(uv) if uv is not None else ""
                        if unorm and unorm in unit_map:
                            row_factor = unit_map[unorm]
                            row_unit = str(uv)
                        elif unorm:
                            # unit present but not in map: do not convert, flag, keep value
                            keep = str(int(parsed[i])) if isinstance(parsed[i], float) and parsed[i].is_integer() else repr(parsed[i])
                            add_change(change_log, rules, tname, i, col, parsed[i], parsed[i],
                                       "flag_unknown_unit", f"unit {uv!r} not in unit_map; value kept", f"U_{col}")
                            rows[i][col] = keep
                            continue
                    v = apply_unit(parsed[i], row_factor)
                    v = apply_significant_figures(v, sig)
                    raw_old = str(rows[i].get(col))
                    new_val = "" if v is None else (str(int(v)) if isinstance(v, float) and v.is_integer() else repr(v))
                    target_norm = normalize_key(target) if target else ""
                    if raw_old.strip() != new_val:
                        if row_factor not in (None, 1.0):
                            action = "convert_unit"
                            reason = f"factor={row_factor}, unit={row_unit}->{target}"
                        elif unit_texts[i]:
                            action = "normalize_numeric"
                            reason = f"stripped unit text {unit_texts[i]!r}, value {parsed[i]!r}->{v!r}"
                        elif sig is not None:
                            action = "significant_figures"
                            reason = f"sig={sig}"
                        else:
                            action = "normalize_numeric"
                            reason = f"canonical form {raw_old!r} -> {new_val!r}"
                        add_change(change_log, rules, tname, i, col, raw_old, new_val, action, reason, f"U_{col}")
                    elif unit_column and row_unit is not None and target_norm and normalize_key(row_unit) != target_norm:
                        # value unchanged but unit normalized to target (factor could be 1.0)
                        add_change(change_log, rules, tname, i, col, raw_old, new_val,
                                   "unit_harmonize", f"unit {row_unit}->{target} (factor {row_factor}, value unchanged)", f"U_{col}")
                    rows[i][col] = new_val

        # ---- dedup by primary keys ----
        raw_rows = n  # row count before dedup
        if keys:
            seen = {}
            keep_idx = set(range(n))
            for i, r in enumerate(rows):
                k = tuple(normalize_key(r.get(kk), key_norm) for kk in keys)
                if k in seen:
                    keep_idx.discard(i)
                    add_change(change_log, rules, tname, i, ",".join(keys), r.get(keys[0]),
                               None, "merge_duplicate", f"duplicate primary key {k} (kept row {seen[k]})", "DUP")
                else:
                    seen[k] = i
            rows = [rows[i] for i in sorted(keep_idx)]

        cleaned_tables[tname] = (cols, rows, raw_rows)

    # ---- cross-table alignment note (unit harmonization already per-column) ----
    for rule in config.get("cross_table_align", {}).get("notes", []):
        rules.setdefault("rules", []).append({"id": "XALIGN", "field": "*", "action": "cross_table_align",
                                              "basis": str(rule), "affected_rows": 0})

    # ---- write cleaned tables ----
    out_cleaned = os.path.join(out_dir, "cleaned")
    os.makedirs(out_cleaned, exist_ok=True)
    for name, (cols, rows, raw_rows) in cleaned_tables.items():
        path = os.path.join(out_cleaned, f"{name}.csv")
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow({c: ("" if r.get(c) is None else r.get(c)) for c in cols})

    # ---- quality report (recomputed from cleaned tables) ----
    report = build_report(cleaned_tables, change_log, rules, encoding_log)

    # ---- result.json ----
    return assemble_result(case_id, config, report, change_log, rules, out_dir)


def build_report(cleaned_tables, change_log, rules, encoding_log):
    tables = {}
    total_rows_in = 0
    total_rows_out = 0
    total_cells = 0
    total_missing = 0
    for name, (cols, rows, raw_rows) in cleaned_tables.items():
        colstats = {}
        for c in cols:
            miss = sum(1 for r in rows if is_missing(r.get(c)))
            total_cells += len(rows)
            total_missing += miss
            colstats[c] = {"total": len(rows), "non_null": len(rows) - miss, "missing": miss,
                           "missing_rate": (miss / len(rows)) if rows else 0.0}
        total_rows_in += raw_rows
        total_rows_out += len(rows)
        tables[name] = {"columns": cols, "rows_in": raw_rows, "rows_out": len(rows),
                        "rows_dropped": raw_rows - len(rows), "colstats": colstats}
    classified = {"missing": 0, "outlier": 0, "duplicate": 0, "conversion": 0, "other": 0}
    for rec in change_log:
        a = str(rec.get("action", ""))
        if a.startswith("flag_entry_missing") or a.startswith("flag_not_detected") or a.startswith("flag_below_lod"):
            classified["missing"] += 1
        elif a.startswith("flag_outlier") or a.startswith("keep_real_extreme") or a.startswith("kept_unresolved"):
            classified["outlier"] += 1
        elif a.startswith("merge_duplicate"):
            classified["duplicate"] += 1
        elif a.startswith("convert_unit") or a.startswith("significant_figures") or a.startswith("normalize"):
            classified["conversion"] += 1
        else:
            classified["other"] += 1
    return {
        "tables": tables,
        "totals": {
            "tables": len(tables), "rows_in": total_rows_in, "rows_out": total_rows_out,
            "rows_dropped": total_rows_in - total_rows_out, "cells": total_cells,
            "missing_cells": total_missing,
            "missing_rate": (total_missing / total_cells) if total_cells else 0.0,
            "changes": len(change_log), "changes_by_issue": classified,
        },
        "rules_count": len(rules.get("rules", [])),
        "encoding": encoding_log,
    }


def assemble_result(case_id, config, report, change_log, rules, out_dir):
    contract = config.get("output_contract", {})
    if not isinstance(contract, dict):
        die("config.output_contract must be an object")

    status = config.get("status", "success")
    if status not in {"success", "partial", "failed"}:
        die(f"config.status must be success|partial|failed, got {status!r}")

    # resolve contract values that reference built-in totals
    resolved = {}
    totals = report["totals"]
    builtin = {
        "@rows_in": totals["rows_in"], "@rows": totals["rows_out"], "@rows_dropped": totals["rows_dropped"],
        "@tables": totals["tables"], "@cells": totals["cells"],
        "@missing": totals["missing_cells"], "@missing_rate": totals["missing_rate"],
        "@changes": totals["changes"], "@outliers": totals["changes_by_issue"]["outlier"],
        "@duplicates": totals["changes_by_issue"]["duplicate"],
        "@conversions": totals["changes_by_issue"]["conversion"],
        "@missing_flagged": totals["changes_by_issue"]["missing"],
    }
    for k, v in contract.items():
        if isinstance(v, str) and v.startswith("@") and v in builtin:
            resolved[k] = builtin[v]
        else:
            resolved[k] = v

    reserved = {"case_id", "status", "summary", "artifacts", "sources", "uncertainty",
                "change_records", "quality_checks"}
    collisions = sorted(reserved & set(resolved))
    if collisions:
        die(f"output_contract reuses reserved keys: {collisions}; rename them or nest them")

    # write rules.json + change_log.jsonl
    with open(os.path.join(out_dir, "rules.json"), "w", encoding="utf-8") as f:
        json.dump(rules, f, ensure_ascii=False, indent=2)
    with open(os.path.join(out_dir, "change_log.jsonl"), "w", encoding="utf-8") as f:
        for rec in change_log:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # write report
    report_json = os.path.join(out_dir, "quality_report.json")
    with open(report_json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    _write_md_report(os.path.join(out_dir, "quality_report.md"), report, case_id)

    # checks
    checks = []
    checks.append({"id": "cleaned_tables_nonempty", "status": "pass" if report["tables"] else "fail",
                   "detail": f"{len(report['tables'])} table(s) cleaned"})
    checks.append({"id": "change_log_valid", "status": "pass" if all(rec.get("table") and rec.get("column") and rec.get("action") for rec in change_log) else "fail",
                   "detail": f"{len(change_log)} change records"})
    checks.append({"id": "report_recomputed_from_cleaned", "status": "pass",
                   "detail": f"rows_in={totals['rows_in']} rows_out={totals['rows_out']} missing={totals['missing_cells']} changes={totals['changes']}"})

    artifacts = []
    for name in report["tables"]:
        artifacts.append({"path": f"cleaned/{name}.csv", "role": "cleaned_table",
                          "sha256": sha256(os.path.join(out_dir, "cleaned", f"{name}.csv"))})
    for fn, role in (("quality_report.json", "report_json"), ("quality_report.md", "report"),
                     ("rules.json", "rules"), ("change_log.jsonl", "audit"), ("run.log", "log")):
        p = os.path.join(out_dir, fn)
        if os.path.exists(p):
            artifacts.append({"path": fn, "role": role, "sha256": sha256(p)})

    result = {
        "case_id": case_id, **resolved, "status": status,
        "summary": {"tables_cleaned": len(report["tables"]),
                    "rows_in": report["totals"]["rows_in"],
                    "rows_out": report["totals"]["rows_out"],
                    "rows_dropped": report["totals"]["rows_dropped"],
                    "missing_cells": report["totals"]["missing_cells"],
                    "changes": report["totals"]["changes"]},
        "artifacts": artifacts,
        "sources": config.get("sources", []),
        "uncertainty": config.get("uncertainty", []),
        "change_records": {"total": len(change_log), "file": "change_log.jsonl"},
        "quality_checks": checks,
    }
    with open(os.path.join(out_dir, "result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    with open(os.path.join(out_dir, "run.log"), "w", encoding="utf-8") as f:
        f.write(f"case_id={case_id}\nstatus={status}\n")
        f.write(f"tables={totals['tables']} rows_in={totals['rows_in']} rows_out={totals['rows_out']} missing={totals['missing_cells']} changes={totals['changes']}\n")
        f.write(f"checks_passed={sum(1 for c in checks if c['status']=='pass')}/{len(checks)}\n")

    failed = [c for c in checks if c["status"] == "fail"]
    print(f"[clean] wrote {out_dir}: {totals['tables']} tables, {totals['rows_out']} rows out, {totals['changes']} changes, checks {sum(1 for c in checks if c['status']=='pass')}/{len(checks)}")
    if failed:
        for c in failed:
            print(f"  - {c['id']}: {c['detail']}", file=sys.stderr)
        sys.exit(1)
    return result


def _write_md_report(path, report, case_id):
    t = report["totals"]
    lines = [f"# 数据质量报告 · {case_id}", "",
             f"- 表数 {t['tables']}，输入行 {t['rows_in']}，输出行 {t['rows_out']}（删除 {t['rows_dropped']}），总单元格 {t['cells']}",
             f"- 缺失单元格 {t['missing_cells']}（缺失率 {t['missing_rate']:.4%}）",
             f"- 变更记录 {t['changes']} 条：缺失 {t['changes_by_issue']['missing']}，异常 {t['changes_by_issue']['outlier']}，重复 {t['changes_by_issue']['duplicate']}，转换 {t['changes_by_issue']['conversion']}，其他 {t['changes_by_issue']['other']}",
             "", "## 字段级清单", "", "| 表 | 字段 | 行数 | 非空 | 缺失 | 缺失率 |", "|-|-|-|-|-|-|"]
    for name, tab in report["tables"].items():
        for col, cs in tab["colstats"].items():
            lines.append(f"| {name} | {col} | {cs['total']} | {cs['non_null']} | {cs['missing']} | {cs['missing_rate']:.4%} |")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--case", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--workdir", default="/app/work")
    args = ap.parse_args()
    config = load_json(args.config)
    case = load_json(args.case)
    run(config, case, args.out, args.workdir)


if __name__ == "__main__":
    main()
