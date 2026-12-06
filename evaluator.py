"""Evaluation of IMPORTED docking scores. This module contains no docking engine and never runs docking.

What it does: validates and organises scores reported by an external docking program, ranks ligands, computes clearly
defined derived metrics, applies a user-adjustable screening threshold, and records data-quality warnings.
What it does NOT do: it does not predict or measure binding affinity, does not establish activity or selectivity, and
does not validate the docking protocol (it only records a re-docking RMSD if the user supplies one).

Conventions (explicit, user-controlled)
* ``more_negative_is_better=True`` (default, e.g. AutoDock Vina-type kcal/mol scores): lower = more favourable.
  Set False for scoring functions where higher is better; ligand-efficiency and the Ki-equivalent are then not computed.
* ``weak_threshold`` (default -6.0, kcal/mol) and ``score_resolution`` (default 1.0) are heuristics chosen by convention,
  not validated cut-offs; both are recorded in the result parameters.
"""
from __future__ import annotations

import csv
import io
import math
from typing import Any, Mapping, Sequence

from core.exceptions import ValidationError
from core.results import QualityCheck, ScientificResult, canonical_checksum

MODULE = "docking_evaluator"
ALGORITHM_VERSION = "1.0.0"
METHOD = "Evaluation of imported docking scores (ranking, derived metrics, user-set threshold)"
MAX_ROWS = 10_000
_RT_KCAL_298 = 0.001987204 * 298.15

REFERENCES = [
    "Trott O., Olson A.J. (2010) AutoDock Vina: improving the speed and accuracy of docking with a new scoring function, efficient optimization, and multithreading. J Comput Chem 31:455-461.",
    "Hopkins A.L., Groom C.R., Alex A. (2004) Ligand efficiency: a useful metric for lead selection. Drug Discovery Today 9(10):430-431.",
]
LIMITATIONS = [
    "Docking scores are model outputs of one scoring function; they are NOT measured binding affinities and are not comparable across different programs or settings.",
    "A favourable score does not demonstrate binding, biological activity or selectivity; an unfavourable score does not demonstrate their absence.",
    "Reported scoring errors are often larger than score differences between top-ranked ligands; ligands whose scores differ by less than the chosen resolution are placed in the same rank group and are not distinguishable by this analysis.",
    "The threshold and resolution are user-adjustable heuristics, not validated cut-offs.",
    "The platform does not check pose quality, protonation, tautomers, receptor preparation or search exhaustiveness.",
    "Re-docking RMSD is accepted from the user; it was not computed or verified here.",
    "Ligand efficiency divides a score by heavy-atom count and is meaningful only for kcal/mol-like scores where more negative is better.",
]

_ALIASES = {"ligand": ("ligand", "name", "compound", "id", "molecule", "ligand_id", "compound_id"),
            "score": ("score", "affinity", "dg", "delta_g", "energy", "binding_energy", "docking_score", "vina_score"),
            "heavy_atoms": ("heavy_atoms", "ha", "n_heavy", "heavy_atom_count", "num_heavy_atoms")}


def parse_docking_csv(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse CSV/TSV/semicolon text with a header row. Returns (rows, parse_warnings). Non-numeric scores are kept as None so the
    evaluator can report them as dropped rows; nothing is silently discarded."""
    text = (text or "").lstrip("\ufeff")
    if not text.strip():
        raise ValidationError("The file is empty.")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    rows = [r for r in reader if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise ValidationError("Expected a header row and at least one data row.")
    header = [h.strip().lower().replace(" ", "_") for h in rows[0]]
    idx: dict[str, int] = {}
    for key, names in _ALIASES.items():
        for n in names:
            if n in header:
                idx[key] = header.index(n)
                break
    missing = [k for k in ("ligand", "score") if k not in idx]
    if missing:
        raise ValidationError(f"Missing required column(s): {', '.join(missing)}. Found headers: {', '.join(header)}. "
                              f"Accepted names for ligand: {', '.join(_ALIASES['ligand'])}; for score: {', '.join(_ALIASES['score'])}.")
    if len(rows) - 1 > MAX_ROWS:
        raise ValidationError(f"Too many rows (limit {MAX_ROWS}).")
    out, warns = [], []
    for n, r in enumerate(rows[1:], start=2):
        def cell(k):
            return r[idx[k]].strip() if k in idx and idx[k] < len(r) else ""
        sc, ha = cell("score"), cell("heavy_atoms")
        try:
            score = float(sc.replace(",", ".")) if sc else None
        except ValueError:
            score = None
            warns.append(f"Line {n}: score '{sc}' is not numeric.")
        try:
            hav = float(ha) if ha else None
        except ValueError:
            hav = None
            warns.append(f"Line {n}: heavy-atom count '{ha}' is not numeric and was ignored.")
        out.append({"ligand": cell("ligand"), "score": score, "heavy_atoms": hav})
    return out, warns


def evaluate_docking_scores(rows: Sequence[Mapping[str, Any]], *, target: str = "", score_name: str = "docking score", score_unit: str = "kcal/mol",
                            more_negative_is_better: bool = True, weak_threshold: float = -6.0, score_resolution: float = 1.0,
                            reference_score: float | None = None, redock_rmsd: float | None = None,
                            include_ki_conversion: bool = False) -> ScientificResult:
    if score_resolution < 0:
        raise ValidationError("score_resolution must be >= 0.")
    if len(rows) > MAX_ROWS:
        raise ValidationError(f"Too many rows (limit {MAX_ROWS}).")
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for i, r in enumerate(rows, start=1):
        name = (str(r.get("ligand") or "")).strip()
        sc = r.get("score")
        if sc is None or (isinstance(sc, float) and math.isnan(sc)):
            if name or sc is not None:  # a completely blank row is not data
                dropped.append({"row": i, "ligand": name, "reason": "score missing" if name else "ligand name and score missing"})
            continue
        try:
            scf = float(sc)
        except (TypeError, ValueError):
            dropped.append({"row": i, "ligand": name, "reason": f"score '{sc}' is not numeric"})
            continue
        if math.isinf(scf):
            raise ValidationError(f"Row {i}: score is infinite.")
        if not name:
            dropped.append({"row": i, "ligand": "", "reason": "ligand name missing"})
            continue
        ha = r.get("heavy_atoms")
        ha = None if ha is None or (isinstance(ha, float) and math.isnan(ha)) or float(ha) <= 0 else float(ha)
        kept.append({"row": i, "ligand": name, "score": scf, "heavy_atoms": ha})
    if not kept:
        raise ValidationError("No valid rows: each ligand needs a name and a numeric score.")
    warnings: list[str] = []
    checks: list[QualityCheck] = []
    if dropped:
        warnings.append(f"{len(dropped)} row(s) were not evaluated: " + "; ".join(f"row {d['row']} ('{d['ligand']}'): {d['reason']}" for d in dropped[:10]) + (" …" if len(dropped) > 10 else ""))
        checks.append(QualityCheck("incomplete_rows", "warning", f"{len(dropped)} dropped"))
    else:
        checks.append(QualityCheck("incomplete_rows", "passed", "All rows complete."))
    names = [k["ligand"] for k in kept]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        warnings.append("Duplicate ligand names (kept as separate rows, not merged): " + ", ".join(dup[:10]))
        checks.append(QualityCheck("duplicate_ligand_names", "warning", ", ".join(dup[:10])))
    else:
        checks.append(QualityCheck("duplicate_ligand_names", "passed", "No duplicates."))
    kcal = score_unit.lower().replace(" ", "") in ("kcal/mol", "kcalmol-1", "kcal·mol-1")
    if kcal and more_negative_is_better:
        pos = [k["ligand"] for k in kept if k["score"] >= 0]
        if pos:
            warnings.append("Non-negative scores (unfavourable/repulsive under this convention): " + ", ".join(pos[:10]))
        big = [k["ligand"] for k in kept if k["score"] < -20]
        if big:
            warnings.append("Scores below −20 kcal/mol are implausible for typical small-molecule docking; check for clashes or scoring artefacts: " + ", ".join(big[:10]))
    sign = 1.0 if more_negative_is_better else -1.0
    ordered = sorted(kept, key=lambda k: (sign * k["score"], k["row"]))
    best = ordered[0]["score"]
    group, anchor = 1, None   # a new group starts when a score differs from the group's FIRST score by >= resolution
    table = []
    for rank, k in enumerate(ordered, 1):
        if anchor is None:
            anchor = k["score"]
        else:
            differs = (abs(k["score"] - anchor) >= score_resolution) if score_resolution > 0 else (k["score"] != anchor)
            if differs:
                group += 1
                anchor = k["score"]
        meets = (k["score"] <= weak_threshold) if more_negative_is_better else (k["score"] >= weak_threshold)
        le = (-k["score"] / k["heavy_atoms"]) if (kcal and more_negative_is_better and k["heavy_atoms"]) else None
        row = {"rank": rank, "rank_group": group, "ligand": k["ligand"], "score": k["score"], "delta_to_best": abs(k["score"] - best),
               "heavy_atoms": k["heavy_atoms"], "ligand_efficiency": le, "meets_threshold": bool(meets), "source_row": k["row"]}
        if include_ki_conversion and kcal and more_negative_is_better:
            row["ki_equivalent_nM"] = math.exp(max(min(k["score"] / _RT_KCAL_298, 50), -50)) * 1e9
        table.append(row)
    n_groups = max(t["rank_group"] for t in table)
    if len(table) > 1 and n_groups == 1:
        warnings.append(f"All ligands lie within the score resolution ({score_resolution:g} {score_unit}): this analysis cannot rank them.")
    top_group = [t for t in table if t["rank_group"] == 1]
    if len(top_group) > 1 and n_groups > 1:
        warnings.append(f"The top {len(top_group)} ligands are within {score_resolution:g} {score_unit} of each other and are not distinguishable by score.")
    n_below = sum(1 for t in table if not t["meets_threshold"])
    if redock_rmsd is None:
        checks.append(QualityCheck("redocking_validation", "not_tested", "No re-docking RMSD supplied; protocol validity is unknown."))
        warnings.append("No re-docking RMSD supplied: the docking protocol has not been validated by this analysis.")
    elif redock_rmsd > 2.0:
        checks.append(QualityCheck("redocking_validation", "failed", f"Re-docking RMSD {redock_rmsd:.2f} Å exceeds the conventional 2.0 Å criterion."))
        warnings.append(f"Re-docking RMSD {redock_rmsd:.2f} Å exceeds 2.0 Å: the protocol failed the usual pose-reproduction criterion; scores should not be relied on.")
    else:
        checks.append(QualityCheck("redocking_validation", "passed", f"Supplied re-docking RMSD {redock_rmsd:.2f} Å (≤ 2.0 Å; value accepted from the user, not verified)."))
    if reference_score is not None:
        worse = [t["ligand"] for t in table if (t["score"] > reference_score if more_negative_is_better else t["score"] < reference_score)]
        checks.append(QualityCheck("reference_comparison", "passed", f"{len(worse)} ligand(s) score less favourably than the reference ({reference_score:g} {score_unit})."))
    params = {"target": target, "score_name": score_name, "score_unit": score_unit, "more_negative_is_better": more_negative_is_better,
              "weak_threshold": weak_threshold, "score_resolution": score_resolution, "reference_score": reference_score, "redock_rmsd": redock_rmsd,
              "include_ki_conversion": include_ki_conversion}
    result = {"table": table, "n_evaluated": len(table), "n_dropped": len(dropped), "dropped_rows": dropped, "n_rank_groups": n_groups,
              "n_not_meeting_threshold": n_below, "best_ligand": table[0]["ligand"], "best_score": table[0]["score"],
              "definitions": {"rank_group": f"ligands whose scores differ by less than {score_resolution:g} {score_unit} share a group (heuristic resolution, user-adjustable)",
                              "meets_threshold": f"score {'<=' if more_negative_is_better else '>='} {weak_threshold:g} {score_unit} (screening heuristic, not a validated cut-off)",
                              "ligand_efficiency": "-score / heavy-atom count (kcal/mol per heavy atom); only for kcal/mol-like scores where more negative is better",
                              "ki_equivalent_nM": "exp(score/RT) with RT at 298.15 K, a thermodynamic CONVERSION OF THE SCORE; not a measured or predicted Ki (only present when requested)"},
              "interpretation": "These are rankings of scores reported by another program. They are not binding affinities and do not demonstrate activity or selectivity."}
    sr = ScientificResult(module=MODULE, method=METHOD, algorithm_version=ALGORITHM_VERSION, parameters=params,
                          input_summary={"n_rows_submitted": len(rows), "n_evaluated": len(table), "n_dropped": len(dropped), "target": target, "score_name": score_name},
                          input_checksum=canonical_checksum({"rows": [{k: r.get(k) for k in ("ligand", "score", "heavy_atoms")} for r in rows], "params": params}),
                          result=result, uncertainty={"note": "No statistical uncertainty is available: docking scores are deterministic outputs; their error relative to experiment is unknown here."},
                          quality_checks=checks, warnings=warnings, limitations=LIMITATIONS, references=REFERENCES)
    return sr.finalize()


def to_ui_result(sr: ScientificResult) -> dict[str, Any]:
    """Shape consumed by the existing UI/report/review code (no Ki headline; Ki-equivalent only if it was requested)."""
    r, p = sr.result, sr.parameters
    meets = "Meets threshold" if p["more_negative_is_better"] else "Meets threshold (higher is better)"
    table = [{"rank": t["rank"], "rank_group": t["rank_group"], "ligand": t["ligand"], "dg": t["score"], "ki_nm": t.get("ki_equivalent_nM"),
              "heavy_atoms": t["heavy_atoms"], "le": t["ligand_efficiency"], "class": meets if t["meets_threshold"] else "Below threshold (heuristic)",
              "level": "GREEN" if t["meets_threshold"] else "AMBER", "notes": ""} for t in r["table"]]
    flags = [{"level": "AMBER", "msg": w} for w in sr.warnings] + \
            [{"level": "RED", "msg": c.detail} for c in sr.quality_checks if c.status == "failed"]
    level = "RED" if any(c.status == "failed" for c in sr.quality_checks) else ("AMBER" if (sr.warnings or r["n_not_meeting_threshold"]) else "GREEN")
    flags.append({"level": "AMBER", "msg": "Docking scores are rank-ordering heuristics, not measured affinities; confirm with orthogonal computation and biophysical assays."})
    return {"target": p["target"], "reference_dg": p["reference_score"], "redock_rmsd": p["redock_rmsd"], "table": table, "n": r["n_evaluated"],
            "n_weak": r["n_not_meeting_threshold"], "best": r["best_ligand"], "best_dg": r["best_score"], "flags": flags, "level": level,
            "status": sr.status, "analysis_id": sr.analysis_id, "score_unit": p["score_unit"], "score_name": p["score_name"],
            "weak_threshold": p["weak_threshold"], "n_dropped": r["n_dropped"], "scientific": sr.to_dict()}
