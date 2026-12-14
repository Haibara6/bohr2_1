#!/usr/bin/env python3
"""Deterministic finalize step for the scientific-data-cleaning skill.

This script does the parts that must never be hand-written:
  * re-compute every number in the quality report from the cleaned tables + change log
    (so the report cannot drift from the results);
  * assemble result.json with case_id, the full output_contract, status, sources,
    uncertainty, change_records and quality_checks;
  * run a consistency self-check and exit non-zero on failure.

The agent is still responsible for the *semantic* work: reading the data dictionary
and workorder, performing the cleaning, and writing cleaned/ tables, rules.json and
change_log.jsonl. This script turns those into a verifiable deliverable package.

Usage:
  python3 finalize.py --case /input/case.json --payload /app/work/payload.json \
      --cleaned /app/work/cleaned --rules /app/work/rules.json \
      --changes /app/work/change_log.jsonl --out /app/output [--check-only]
"""
import argparse
import hashlib
import json
import os
import sys

try:
    import pandas as pd  # type: ignore
    _HAS_PANDAS = True
except Exception:  # pragma: no cover
    _HAS_PANDAS = False


def die(msg):
    print(f"[finalize] ERROR: {msg}", file=sys.stderr)
    sys.exit(2)


def load_json(path, required=False):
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
        return v != v  # NaN
    s = str(v).strip()
    return s == "" or s.lower() in {"nan", "none", "null", "na", "n/a"}


def load_table(path):
    """Return (columns, rows) where rows is a list of dicts keyed by column name."""
    if _HAS_PANDAS:
        df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
        df = df.where(pd.notna(df), None)
        cols = [str(c) for c in df.columns]
        rows = [dict(zip(cols, [None if (v is None or (isinstance(v, float) and v != v)) else v for v in row])) for row in df.itertuples(index=False, name=None)]
        return cols, rows
    import csv
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        cols = list(reader.fieldnames or [])
        rows = []
        for r in reader:
            rows.append({k: (r.get(k) if r.get(k) is not None else None) for k in cols})
    return cols, rows


def read_change_log(path):
    if not os.path.exists(path):
        return []
    recs = []
    with open(path, "r", encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception as e:
                die(f"change_log.jsonl line {i} is not valid JSON: {e}")
            rec.setdefault("_line", i)
            recs.append(rec)
    return recs


def classify_action(action):
    a = str(action or "")
    if a.startswith("flag_entry_missing") or a.startswith("flag_not_detected") or a.startswith("flag_below_lod"):
        return "missing"
    if (a.startswith("flag_outlier") or a.startswith("outlier_") or a.startswith("keep_real_extreme")
            or a.startswith("kept_real_extreme") or a.startswith("kept_unresolved") or a.startswith("keep_unresolved")
            or a in {"winsorize", "correct_typo", "remove_outlier"}):
        return "outlier"
    if a.startswith("merge_duplicate") or a.startswith("drop_duplicate"):
        return "duplicate"
    if a.startswith("convert_unit") or a.startswith("convert_format") or a.startswith("parse_number") or a.startswith("normalize_key"):
        return "conversion"
    return "other"


def compute_stats(cleaned_dir):
    """Per-table, per-column counts from the cleaned tables."""
    tables = {}
    if os.path.isdir(cleaned_dir):
        for name in sorted(os.listdir(cleaned_dir)):
            p = os.path.join(cleaned_dir, name)
            if not os.path.isfile(p) or not name.lower().endswith((".csv", ".tsv", ".txt")):
                continue
            cols, rows = load_table(p)
            colstats = {}
            for c in cols:
                total = len(rows)
                miss = sum(1 for r in rows if is_missing(r.get(c)))
                colstats[c] = {
                    "total": total,
                    "non_null": total - miss,
                    "missing": miss,
                    "missing_rate": (miss / total) if total else 0.0,
                }
            tables[name] = {"columns": cols, "rows": len(rows), "colstats": colstats}
    return tables


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--payload", required=True)
    ap.add_argument("--cleaned", required=True)
    ap.add_argument("--rules", required=True)
    ap.add_argument("--changes", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)

    case = load_json(args.case, required=True)
    payload = load_json(args.payload, required=True)
    rules = load_json(args.rules, required=False)
    changes = read_change_log(args.changes)

    case_id = case.get("case_id") or case.get("id") or payload.get("case_id")
    if not case_id:
        die("case_id not found in --case or --payload")

    # Validate change log records carry the required keys.
    change_errors = []
    for rec in changes:
        for k in ("table", "column", "action", "rule_id"):
            if not rec.get(k):
                change_errors.append(f"line {rec.get('_line')}: missing '{k}'")

    stats = compute_stats(args.cleaned)
    total_rows = sum(t["rows"] for t in stats.values())
    total_cells = sum(cs["total"] for t in stats.values() for cs in t["colstats"].values())
    total_missing = sum(cs["missing"] for t in stats.values() for cs in t["colstats"].values())

    classified = {"missing": 0, "outlier": 0, "duplicate": 0, "conversion": 0, "other": 0}
    for rec in changes:
        classified[classify_action(rec.get("action"))] += 1

    # Build quality report (numbers derived ONLY from the data above).
    report = {
        "tables": stats,
        "totals": {
            "tables": len(stats),
            "rows": total_rows,
            "cells": total_cells,
            "missing_cells": total_missing,
            "missing_rate": (total_missing / total_cells) if total_cells else 0.0,
            "changes": len(changes),
            "changes_by_issue": classified,
        },
        "rules_count": (len(rules.get("rules", [])) if isinstance(rules, dict) else len(rules) if isinstance(rules, list) else 0),
    }

    # Assemble result.json.
    contract = payload.get("output_contract", {})
    if not isinstance(contract, dict):
        die("payload.output_contract must be an object")
    status = payload.get("status", "success")
    if status not in {"success", "partial", "failed"}:
        die(f"payload.status must be success|partial|failed, got {status!r}")

    # ---- Stage 1: copy cleaned tables, rules and change log into out/. ----
    out_cleaned = os.path.join(args.out, "cleaned")
    os.makedirs(out_cleaned, exist_ok=True)
    for name in stats:
        with open(os.path.join(args.cleaned, name), "rb") as f:
            data = f.read()
        with open(os.path.join(out_cleaned, name), "wb") as f:
            f.write(data)

    for src_path, dst_name in ((args.rules, "rules.json"), (args.changes, "change_log.jsonl")):
        if src_path and os.path.exists(src_path):
            with open(src_path, "r", encoding="utf-8") as f:
                content = f.read()
            with open(os.path.join(args.out, dst_name), "w", encoding="utf-8") as f:
                f.write(content)

    # ---- Stage 2: write the quality report (numbers derived only from stats/changes). ----
    report_json_path = os.path.join(args.out, "quality_report.json")
    with open(report_json_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    _write_markdown_report(os.path.join(args.out, "quality_report.md"), report, case_id)

    # ---- Stage 3: consistency checks, then run.log, then artifacts and result.json. ----
    # checks run before writing result.json so they land inside it.
    checks = []
    reserved = {"case_id", "status", "summary", "artifacts", "sources", "uncertainty",
                "change_records", "quality_checks"}
    collisions = sorted(reserved & set(contract))
    checks.append({
        "id": "contract_field_collision",
        "status": "fail" if collisions else "pass",
        "detail": (f"output_contract reuses reserved keys: {collisions}; rename them or nest the "
                   f"contract under output_contract_values before submitting"
                   if collisions else "no collision with reserved keys"),
    })
    missing_contract = [k for k in (payload.get("_contract_fields", []) or []) if k not in {**contract, "case_id": case_id}]
    checks.append({
        "id": "contract_fields_present",
        "status": "pass" if not missing_contract else "fail",
        "detail": ("all declared contract fields present" if not missing_contract
                   else f"missing fields: {missing_contract}"),
    })
    checks.append({
        "id": "change_log_valid",
        "status": "pass" if not change_errors else "fail",
        "detail": "change log records well-formed" if not change_errors else "; ".join(change_errors[:5]),
    })
    checks.append({
        "id": "cleaned_tables_nonempty",
        "status": "pass" if stats else "fail",
        "detail": f"at least one cleaned table read ({len(stats)} found)",
    })
    claimed_out = (payload.get("summary") or {}).get("rows_out")
    if claimed_out is not None:
        ok = (int(claimed_out) == total_rows)
        checks.append({
            "id": "summary_rows_out_consistent",
            "status": "pass" if ok else "fail",
            "detail": f"summary.rows_out={claimed_out} vs cleaned rows={total_rows}",
        })
    # The report is recomputed from cleaned/ and change_log in the same run, so its
    # numbers agree with result.json by construction; record that this recomputation ran.
    checks.append({
        "id": "report_recomputed_from_cleaned",
        "status": "pass",
        "detail": f"report totals recomputed from cleaned tables (rows={total_rows}, missing={total_missing}, changes={len(changes)})",
    })

    log_lines = [
        f"case_id={case_id}",
        f"status={status}",
        f"cleaned_tables={len(stats)} rows={total_rows} missing={total_missing}",
        f"changes={len(changes)} {classified}",
        f"checks_passed={sum(1 for c in checks if c['status'] == 'pass')}/{len(checks)}",
    ]
    with open(os.path.join(args.out, "run.log"), "w", encoding="utf-8") as f:
        f.write("\n".join(log_lines) + "\n")

    # Artifacts are hashed after every deliverable file exists, so run.log is included.
    artifacts = []
    for name in stats:
        artifacts.append({"path": f"cleaned/{name}", "role": "cleaned_table",
                          "sha256": sha256(os.path.join(out_cleaned, name))})
    for fn, role in (("quality_report.json", "report_json"), ("quality_report.md", "report"),
                     ("rules.json", "rules"), ("change_log.jsonl", "audit"), ("run.log", "log")):
        p = os.path.join(args.out, fn)
        if os.path.exists(p):
            artifacts.append({"path": fn, "role": role, "sha256": sha256(p)})

    result = {
        "case_id": case_id,
        **contract,
        "status": status,
        "summary": payload.get("summary", {}),
        "artifacts": artifacts,
        "sources": payload.get("sources", []),
        "uncertainty": payload.get("uncertainty", []),
        "change_records": {"total": len(changes), "file": "change_log.jsonl"},
        "quality_checks": checks,
    }

    with open(os.path.join(args.out, "result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    failed = [c for c in checks if c["status"] == "fail"]
    print(f"[finalize] wrote {args.out}: {len(stats)} tables, {total_rows} rows, {len(changes)} changes, checks {sum(1 for c in checks if c['status']=='pass')}/{len(checks)}")
    if failed:
        print(f"[finalize] CONSISTENCY CHECK FAILED: {len(failed)} failing check(s)", file=sys.stderr)
        for c in failed:
            print(f"  - {c['id']}: {c['detail']}", file=sys.stderr)
        sys.exit(1)


def _write_markdown_report(path, report, case_id):
    lines = [f"# 数据质量报告 · {case_id}", ""]
    t = report["totals"]
    lines.append(f"- 表数 {t['tables']}，总行数 {t['rows']}，总单元格 {t['cells']}")
    lines.append(f"- 缺失单元格 {t['missing_cells']}（缺失率 {t['missing_rate']:.4%}）")
    lines.append(f"- 变更记录 {t['changes']} 条：缺失 {t['changes_by_issue']['missing']}，异常 {t['changes_by_issue']['outlier']}，重复 {t['changes_by_issue']['duplicate']}，转换 {t['changes_by_issue']['conversion']}，其他 {t['changes_by_issue']['other']}")
    lines.append("")
    lines.append("## 字段级清单")
    lines.append("")
    lines.append("| 表 | 字段 | 行数 | 非空 | 缺失 | 缺失率 |")
    lines.append("|-|-|-|-|-|-|")
    for name, tab in report["tables"].items():
        for col, cs in tab["colstats"].items():
            lines.append(f"| {name} | {col} | {cs['total']} | {cs['non_null']} | {cs['missing']} | {cs['missing_rate']:.4%} |")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
