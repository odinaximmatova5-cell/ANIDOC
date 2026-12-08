"""Report sections generated from ScientificResult dicts (no Streamlit imports).

Blocks use the neutral document model understood by the DOCX/PDF writers in app.py:
("h1"|"h2", text) · ("p", text) · ("bullets", [text]) · ("table", header, rows, column_weights) · ("alert", level, text) · ("pagebreak",)

Rule: a report never omits an analysis' warnings, limitations or method references.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import zipfile
from typing import Any, Mapping, Sequence

from core.results import canonical_checksum, json_safe

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _s(v: Any) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.6g}"
    if isinstance(v, (list, tuple)):
        return ", ".join(_s(x) for x in v)
    if isinstance(v, dict):
        return "; ".join(f"{k}: {_s(x)}" for k, x in v.items())
    return str(v)


def flatten(d: Mapping[str, Any], prefix: str = "") -> list[tuple[str, Any]]:
    """Scalar and short-list entries of a (possibly nested) dict; lists of records are skipped (shown as their own tables)."""
    out: list[tuple[str, Any]] = []
    for k, v in d.items():
        name = f"{prefix}{k}"
        if isinstance(v, dict):
            out += flatten(v, name + ".")
        elif isinstance(v, (str, int, float, bool)) or v is None:
            out.append((name, v))
        elif isinstance(v, list) and v and all(isinstance(x, (int, float, str)) for x in v) and len(v) <= 12:
            out.append((name, v))
    return out


def formulas_for(sr: Mapping[str, Any]) -> list[str]:
    """Definitions/formulas recorded inside the result itself (never invented here)."""
    r = sr.get("result", {})
    out: list[str] = []
    for key in ("definitions", "formulas"):
        if isinstance(r.get(key), dict):
            out += [f"{k}: {v}" for k, v in r[key].items()]
    if sr.get("module") == "dose_response":
        out.insert(0, "Model: y = Bottom + (Top − Bottom) / (1 + 10^((log10 C − log10 x)·h)); h < 0 for inhibition, h > 0 for stimulation.")
    if "effect_size_definition" in r:
        out.append(f"Effect size: {r['effect_size_definition']}")
    return out


def provenance_blocks(sr: Mapping[str, Any], heading: str = "Method & provenance") -> list[tuple]:
    env = sr.get("environment", {})
    B: list[tuple] = [("h2", heading)]
    B.append(("table", ["Item", "Value"], [
        ["Analysis ID", sr.get("analysis_id", "—")], ["Module", sr.get("module", "—")], ["Method", sr.get("method", "—")],
        ["Algorithm version", sr.get("algorithm_version", "—")], ["Software version", sr.get("software_version", "—")], ["Status", str(sr.get("status", "—")).replace("_", " ")],
        ["Executed (UTC)", sr.get("timestamp_utc", "—")], ["Input checksum (SHA-256)", sr.get("input_checksum", "—")],
        ["Environment", f"Python {env.get('python', '?')}, NumPy {env.get('numpy', '?')}, SciPy {env.get('scipy', '?')}, pandas {env.get('pandas', '?')}"]], [2, 6]))
    if sr.get("input_summary"):
        rows = [[k, _s(v)] for k, v in flatten(sr["input_summary"])]
        if rows:
            B.append(("p", "Input data description:"))
            B.append(("table", ["Item", "Value"], rows, [3, 5]))
    params = [[k, _s(v)] for k, v in flatten(sr.get("parameters", {})) if v is not None]
    if params:
        B.append(("p", "Parameters:"))
        B.append(("table", ["Parameter", "Value"], params, [3, 5]))
    fm = formulas_for(sr)
    if fm:
        B.append(("p", "Formulas and definitions:"))
        B.append(("bullets", fm))
    qc = sr.get("quality_checks") or []
    if qc:
        B.append(("p", "Quality checks:"))
        B.append(("table", ["Check", "Status", "Detail"], [[c["name"], c["status"].replace("_", " "), c.get("detail", "")] for c in qc], [2.4, 1.2, 4.4]))
    for w in sr.get("warnings", []):
        B.append(("alert", "AMBER", w))
    unc = sr.get("uncertainty") or {}
    urows = [[k, _s(v)] for k, v in flatten(unc)]
    if urows:
        B.append(("p", "Uncertainty:"))
        B.append(("table", ["Item", "Value"], urows, [3, 5]))
    if sr.get("limitations"):
        B.append(("p", "Limitations:"))
        B.append(("bullets", list(sr["limitations"])))
    if sr.get("references"):
        B.append(("p", "References (method provenance; not verified online by this software):"))
        B.append(("bullets", list(sr["references"])))
    return B


def statistics_section_blocks(analyses: Sequence[Mapping[str, Any]], section_no: int, limit: int = 30) -> list[tuple]:
    if not analyses:
        return []
    B: list[tuple] = [("pagebreak",), ("h1", f"{section_no}. Statistical analyses"),
                      ("p", f"{len(analyses)} archived statistical analysis(es) for this case" + (f" (first {limit} shown)" if len(analyses) > limit else "") +
                       ". Each lists its exact test, results, assumptions checks, warnings, limitations and references. A p-value does not measure biological importance.")]
    for sr in list(analyses)[:limit]:
        B.append(("h2", f"{sr.get('method', 'Analysis')} — {sr.get('timestamp_utc', '')}"))
        rows = [[k, _s(v)] for k, v in flatten(sr.get("result", {})) if k not in ("effect_size_definition", "interpretation")]
        if rows:
            B.append(("table", ["Quantity", "Value"], rows, [3.5, 4.5]))
        for k, v in sr.get("result", {}).items():
            if k == "comparisons" and v:
                head = list(v[0].keys())
                B.append(("table", head, [[_s(r.get(h)) for h in head] for r in v], [1] * len(head)))
        B += provenance_blocks(sr, "Method & provenance")
    return B


def analysis_index_rows(analyses: Sequence[Mapping[str, Any]], context: Mapping[str, str] | None = None) -> list[list[str]]:
    return [[(context or {}).get(a.get("analysis_id", ""), ""), a.get("analysis_id", ""), a.get("module", ""), a.get("method", ""), a.get("status", ""),
             a.get("algorithm_version", ""), a.get("software_version", ""), a.get("input_checksum", ""), a.get("timestamp_utc", ""), str(len(a.get("warnings", [])))] for a in analyses]


ANALYSIS_INDEX_HEADER = ["Context", "Analysis ID", "Module", "Method", "Status", "Algorithm version", "Software version", "Input checksum (SHA-256)", "Executed (UTC)", "Warnings"]


def build_manifest(case: Mapping[str, Any], software: Mapping[str, Any], generated_utc: str, analyses: Sequence[Mapping[str, Any]], disclaimer: str) -> dict[str, Any]:
    items = [{k: a.get(k) for k in ("analysis_id", "module", "method", "status", "algorithm_version", "software_version", "input_checksum", "timestamp_utc", "environment",
                                    "parameters", "warnings")} for a in analyses]
    body = {"software": dict(software), "generated_utc": generated_utc, "case": {"id": case.get("id"), "name": case.get("name")}, "analyses": items,
            "n_analyses": len(items), "disclaimer": disclaimer,
            "reproducibility_statement": "Each entry records what is needed to re-run the analysis from archived inputs (parameters, input checksum, algorithm and software versions, environment). "
                                         "Reproduction is only claimed when the archived inputs are present and a re-run matches; see the Validation Center."}
    body["analyses_checksum_sha256"] = canonical_checksum(items)
    return json_safe(body)


def _csv_cell(v: Any) -> Any:
    if isinstance(v, str) and v.startswith(_FORMULA_PREFIXES):
        return "'" + v          # neutralise spreadsheet formula injection
    return "" if v is None else v


def csv_zip(sheets: Mapping[str, Any], readme: str) -> bytes:
    """One UTF-8 (BOM) CSV per sheet (a pandas DataFrame each) + README.txt. String cells starting with = + - @ are prefixed with an apostrophe."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, df in sheets.items():
            out = io.StringIO()
            w = csv.writer(out)
            w.writerow([_csv_cell(c) for c in df.columns])
            for row in df.itertuples(index=False):
                w.writerow([_csv_cell(v if not (isinstance(v, float) and v != v) else None) for v in row])
            z.writestr(f"{name}.csv", "\ufeff" + out.getvalue())
        z.writestr("README.txt", readme)
    return buf.getvalue()
