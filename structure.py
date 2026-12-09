"""Protein-structure utilities (no Streamlit imports): PDB parsing, ligand detection, geometric pocket analysis, metadata, chain selection, export.

Caveats built into the outputs
* A structure is described as *experimental* or *computational model* only from what its own records say (EXPDTA/REMARK); unknown stays unknown.
* "Pocket residues" are residues within a distance cut-off of a ligand in THIS structure (geometry only). A pocket derived from a model, a docked pose
  or a distance cut-off is NOT an experimentally confirmed binding site.
* Chain selection filters records; coordinates are never modified.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

NON_LIGAND_RESN = {"HOH", "WAT", "DOD", "NA", "CL", "K", "MG", "ZN", "CA", "SO4", "PO4", "GOL", "EDO", "PEG", "ACT", "DMS",
                   "FMT", "MN", "FE", "CU", "NI", "CD", "IOD", "BR", "NO3", "TRS", "MES", "EPE", "BME", "PG4", "PGE", "1PE",
                   "CO", "HG", "SR", "CS", "RB", "LI", "NH4", "ACE", "NH2", "MPD", "IPA", "EOH"}



def _element(line: str) -> str:
    el = line[76:78].strip() if len(line) >= 78 else ""
    if not el:
        name = line[12:16].strip()
        m = re.search(r"[A-Za-z]", name)
        el = m.group(0) if m else "C"
    return el.upper()


def parse_pdb_atoms(text: str) -> list[dict]:
    atoms = []
    for line in text.splitlines():
        if line.startswith(("ATOM  ", "HETATM")) and len(line) >= 54:
            try:
                atoms.append({
                    "rec": line[:6].strip(), "name": line[12:16].strip(), "resn": line[17:20].strip(),
                    "chain": line[21].strip() or "-", "resi": int(line[22:26]),
                    "x": float(line[30:38]), "y": float(line[38:46]), "z": float(line[46:54]), "el": _element(line)})
            except ValueError:
                continue
    return atoms


def detect_ligands(atoms: list[dict]) -> list[dict]:
    cnt: Counter = Counter()
    for a in atoms:
        if a["rec"] == "HETATM" and a["resn"] not in NON_LIGAND_RESN and a["el"] != "H":
            cnt[(a["resn"], a["chain"], a["resi"])] += 1
    out = [{"resn": k[0], "chain": k[1], "resi": k[2], "n_atoms": v} for k, v in cnt.items() if v >= 6]
    out.sort(key=lambda d: -d["n_atoms"])
    return out


def pocket_analysis(atoms: list[dict], lig_atoms: list[dict], cutoff: float = 5.0) -> pd.DataFrame:
    prot = [a for a in atoms if a["rec"] == "ATOM" and a["el"] != "H"]
    lig = [a for a in lig_atoms if a["el"] != "H"]
    if not prot or not lig:
        return pd.DataFrame()
    P = np.array([[a["x"], a["y"], a["z"]] for a in prot])
    L = np.array([[a["x"], a["y"], a["z"]] for a in lig])
    d = np.linalg.norm(P[:, None, :] - L[None, :, :], axis=2)
    pol_p = np.array([a["el"] in ("N", "O") for a in prot])
    pol_l = np.array([a["el"] in ("N", "O") for a in lig])
    rows: dict[tuple, dict] = {}
    for i, a in enumerate(prot):
        dmin = float(d[i].min())
        if dmin > cutoff:
            continue
        key = (a["chain"], a["resi"], a["resn"])
        r = rows.setdefault(key, {"Residue": f"{a['resn']}{a['resi']}", "Chain": a["chain"], "Min distance (Å)": 99.0,
                                  "Contacts ≤ 4 Å": 0, "Polar contact (Å)": None})
        r["Min distance (Å)"] = min(r["Min distance (Å)"], dmin)
        r["Contacts ≤ 4 Å"] += int((d[i] <= 4.0).sum())
        if pol_p[i] and pol_l.any():
            dp = float(d[i][pol_l].min())
            if dp <= 3.5 and (r["Polar contact (Å)"] is None or dp < r["Polar contact (Å)"]):
                r["Polar contact (Å)"] = dp
    df = pd.DataFrame(rows.values())
    if df.empty:
        return df
    df["Min distance (Å)"] = df["Min distance (Å)"].round(2)
    df["Polar contact (Å)"] = df["Polar contact (Å)"].map(lambda v: round(v, 2) if v is not None and not pd.isna(v) else None)
    df["H-bond candidate"] = df["Polar contact (Å)"].map(lambda v: "yes" if v is not None and not pd.isna(v) else "")
    return df.sort_values("Min distance (Å)").reset_index(drop=True)



_AA3TO1 = {"ALA": "A", "ARG": "R", "ASN": "N", "ASP": "D", "CYS": "C", "GLN": "Q", "GLU": "E", "GLY": "G", "HIS": "H", "ILE": "I", "LEU": "L", "LYS": "K", "MET": "M",
           "PHE": "F", "PRO": "P", "SER": "S", "THR": "T", "TRP": "W", "TYR": "Y", "VAL": "V", "MSE": "M"}
CAVEAT_POCKET = ("Pocket residues are those within the chosen distance of the ligand in this structure (geometry only). A pocket derived from a computational model, a docked pose "
                 "or a distance cut-off is not an experimentally confirmed binding site.")


def parse_header(text: str) -> dict[str, Any]:
    """Metadata read from the file's own records. Missing items are None; nothing is inferred beyond the explicit rules below."""
    h: dict[str, Any] = {"id_code": None, "classification": None, "deposition_date": None, "title": None, "experimental_method": None, "resolution_angstrom": None}
    title: list[str] = []
    for line in text.splitlines():
        if line.startswith("HEADER"):
            h["classification"] = line[10:50].strip() or None
            h["deposition_date"] = line[50:59].strip() or None
            h["id_code"] = line[62:66].strip() or None
        elif line.startswith("TITLE"):
            title.append(line[10:].strip())
        elif line.startswith("EXPDTA"):
            h["experimental_method"] = line[10:].strip() or None
        elif line.startswith("REMARK   2 RESOLUTION."):
            m = re.search(r"RESOLUTION\.\s+([\d.]+)\s+ANGSTROMS", line)
            h["resolution_angstrom"] = float(m.group(1)) if m else None
    h["title"] = " ".join(title) or None
    expd = (h["experimental_method"] or "").upper()
    if "THEORETICAL" in expd or "MODEL" in expd or re.search(r"alphafold|computed structure model|homology model", (h["title"] or ""), re.I):
        h["origin"] = "computational model (per the file's own EXPDTA/TITLE records)"
    elif expd:
        h["origin"] = "experimental (per the file's EXPDTA record; not independently verified here)"
    else:
        h["origin"] = "unknown (no EXPDTA record)"
    return h


def chains_summary(atoms: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for ch in sorted({a["chain"] for a in atoms}):
        prot = [a for a in atoms if a["chain"] == ch and a["rec"] == "ATOM"]
        residues: dict[tuple, str] = {}
        for a in prot:
            residues.setdefault((a["resi"], a["resn"]), a["resn"])
        ordered = sorted(residues)
        het = Counter(a["resn"] for a in atoms if a["chain"] == ch and a["rec"] == "HETATM" and a["resn"] not in ("HOH", "WAT", "DOD"))
        out.append({"chain": ch, "n_residues": len(ordered), "first_residue": ordered[0][0] if ordered else None, "last_residue": ordered[-1][0] if ordered else None,
                    "sequence": "".join(_AA3TO1.get(r, "X") for _, r in ordered), "n_atoms": sum(1 for a in atoms if a["chain"] == ch),
                    "hetero_groups": dict(het)})
    return out


def residue_table(atoms: Sequence[Mapping[str, Any]], chain: str) -> pd.DataFrame:
    seen: dict[tuple, None] = {}
    for a in atoms:
        if a["chain"] == chain and a["rec"] == "ATOM":
            seen.setdefault((a["resi"], a["resn"]), None)
    return pd.DataFrame([{"Chain": chain, "Residue number": i, "Residue": r, "One-letter": _AA3TO1.get(r, "X")} for i, r in sorted(seen)])


def filter_chains(text: str, keep: Sequence[str]) -> str:
    """Keep only ATOM/HETATM/TER records of the selected chains (hetero groups and waters follow their chain) and END. Coordinates untouched."""
    keep_set = set(keep)
    out = []
    for line in text.splitlines():
        if line.startswith(("ATOM  ", "HETATM", "TER")):
            ch = (line[21].strip() or "-") if len(line) > 21 else "-"
            if ch in keep_set:
                out.append(line)
    out.append("END")
    return "\n".join(out) + "\n"


def structure_info(text: str, source: Mapping[str, Any]) -> dict[str, Any]:
    """Everything needed to identify, cite and re-load the structure. ``source`` = {kind, id, name, retrieved_utc}."""
    atoms = parse_pdb_atoms(text)
    return {"source": {**dict(source), "sha256_of_loaded_text": hashlib.sha256(text.encode("utf-8")).hexdigest()}, "header": parse_header(text),
            "counts": {"atoms": len(atoms), "chains": len({a["chain"] for a in atoms}), "protein_residues": sum(c["n_residues"] for c in chains_summary(atoms))},
            "chains": chains_summary(atoms), "ligands": detect_ligands(atoms), "caveats": [CAVEAT_POCKET,
            "B-factor colouring means experimental atomic displacement for experimental structures but a confidence score (e.g. pLDDT) for many computational models."]}


def info_json(info: Mapping[str, Any]) -> str:
    return json.dumps(info, ensure_ascii=False, indent=2, default=str)
