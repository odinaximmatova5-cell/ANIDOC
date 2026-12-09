"""Tests for modules.protein_visualization.structure. The PDB text below is a SYNTHETIC miniature written for the tests (not a real structure)."""
import hashlib, json, math, os, sys, unittest
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from modules.protein_visualization import structure as S  # noqa: E402


def atom(rec, serial, name, resn, chain, resi, x, y, z, el):
    return f"{rec:<6}{serial:>5} {name:<4} {resn:>3} {chain}{resi:>4}    {x:>8.3f}{y:>8.3f}{z:>8.3f}  1.00  0.00          {el:>2}"


PDB = "\n".join([
    "HEADER    TRANSFERASE                             01-JAN-20   9ZZZ",
    "TITLE     SYNTHETIC TEST STRUCTURE FOR UNIT TESTS",
    "EXPDTA    X-RAY DIFFRACTION",
    "REMARK   2 RESOLUTION.    2.60 ANGSTROMS.",
    atom("ATOM", 1, "N", "ALA", "A", 1, 11.104, 6.134, -6.504, "N"), atom("ATOM", 2, "CA", "ALA", "A", 1, 11.639, 6.071, -5.147, "C"),
    atom("ATOM", 3, "CA", "GLY", "A", 2, 14.0, 7.0, -4.0, "C"), atom("ATOM", 4, "O", "GLY", "A", 2, 16.5, 5.2, -3.0, "O"),
    atom("ATOM", 5, "CA", "LYS", "B", 1, 40.0, 40.0, 40.0, "C"),
    atom("HETATM", 6, "C1", "LIG", "A", 100, 12.0, 5.0, -4.0, "C"), atom("HETATM", 7, "C2", "LIG", "A", 100, 13.0, 5.0, -3.0, "C"), atom("HETATM", 8, "C3", "LIG", "A", 100, 14.0, 5.0, -3.0, "C"),
    atom("HETATM", 9, "C4", "LIG", "A", 100, 15.0, 5.0, -3.0, "C"), atom("HETATM", 10, "N1", "LIG", "A", 100, 16.0, 5.0, -3.0, "N"), atom("HETATM", 11, "O1", "LIG", "A", 100, 12.5, 6.0, -3.0, "O"),
    atom("HETATM", 12, "O", "HOH", "A", 200, 20.0, 20.0, 20.0, "O"), "END"]) + "\n"


class TestMetadata(unittest.TestCase):
    def test_header_fields_read_from_the_file_only(self):
        h = S.parse_header(PDB)
        self.assertEqual((h["id_code"], h["classification"], h["deposition_date"], h["experimental_method"], h["resolution_angstrom"]), ("9ZZZ", "TRANSFERASE", "01-JAN-20", "X-RAY DIFFRACTION", 2.6))
        self.assertIn("SYNTHETIC TEST STRUCTURE", h["title"]); self.assertIn("experimental (per the file's EXPDTA record; not independently verified", h["origin"])

    def test_missing_records_stay_unknown_and_models_are_labelled_as_such(self):
        h = S.parse_header(PDB.replace("EXPDTA    X-RAY DIFFRACTION\n", ""))
        self.assertIsNone(h["experimental_method"]); self.assertTrue(h["origin"].startswith("unknown"))
        m = S.parse_header(PDB.replace("X-RAY DIFFRACTION", "THEORETICAL MODEL")); self.assertTrue(m["origin"].startswith("computational model"))
        a = S.parse_header(PDB.replace("SYNTHETIC TEST STRUCTURE FOR UNIT TESTS", "ALPHAFOLD MONOMER V2.0 PREDICTION")); self.assertTrue(a["origin"].startswith("computational model"))

    def test_chain_summary_and_residue_table(self):
        atoms = S.parse_pdb_atoms(PDB); cs = {c["chain"]: c for c in S.chains_summary(atoms)}
        self.assertEqual((cs["A"]["n_residues"], cs["A"]["sequence"], cs["A"]["first_residue"], cs["A"]["last_residue"]), (2, "AG", 1, 2))
        self.assertEqual(cs["A"]["hetero_groups"], {"LIG": 6}); self.assertEqual((cs["B"]["n_residues"], cs["B"]["sequence"]), (1, "K"))     # water excluded from hetero groups
        t = S.residue_table(atoms, "A"); self.assertEqual(list(t["Residue"]), ["ALA", "GLY"]); self.assertEqual(list(t["One-letter"]), ["A", "G"])

    def test_info_records_source_checksum_and_caveats(self):
        info = S.structure_info(PDB, {"kind": "uploaded file", "id": None, "name": "x.pdb", "retrieved_utc": "2026-01-01 00:00:00"})
        self.assertEqual(info["source"]["sha256_of_loaded_text"], hashlib.sha256(PDB.encode()).hexdigest()); self.assertEqual(info["counts"], {"atoms": 12, "chains": 2, "protein_residues": 3})
        self.assertTrue(any("not an experimentally confirmed binding site" in c for c in info["caveats"])); self.assertTrue(any("pLDDT" in c for c in info["caveats"]))
        self.assertEqual(json.loads(S.info_json(info))["header"]["id_code"], "9ZZZ")


class TestChainSelection(unittest.TestCase):
    def test_filter_keeps_selected_chain_records_only_and_does_not_alter_coordinates(self):
        out = S.filter_chains(PDB, ["A"]); atoms = S.parse_pdb_atoms(out)
        self.assertEqual({a["chain"] for a in atoms}, {"A"}); self.assertEqual(len(atoms), 11)       # 4 protein + 6 ligand + 1 water
        orig = {(a["chain"], a["resi"], a["name"]): (a["x"], a["y"], a["z"]) for a in S.parse_pdb_atoms(PDB)}
        for a in atoms: self.assertEqual((a["x"], a["y"], a["z"]), orig[(a["chain"], a["resi"], a["name"])])
        self.assertTrue(out.rstrip().endswith("END")); self.assertEqual({a["chain"] for a in S.parse_pdb_atoms(S.filter_chains(PDB, ["B"]))}, {"B"})
        self.assertEqual(S.parse_pdb_atoms(S.filter_chains(PDB, ["Z"])), [])


class TestPocketAnalysis(unittest.TestCase):
    def test_distances_contacts_and_hbond_candidates_match_hand_computation(self):
        atoms = S.parse_pdb_atoms(PDB); lig = [a for a in atoms if a["resn"] == "LIG"]
        df = S.pocket_analysis(atoms, lig, cutoff=5.0)
        self.assertEqual(set(df["Residue"]), {"ALA1", "GLY2"})                                  # chain B residue at (40,40,40) is far away
        prot = [a for a in atoms if a["rec"] == "ATOM" and a["resn"] == "GLY"]
        dmin = min(math.dist((p["x"], p["y"], p["z"]), (l["x"], l["y"], l["z"])) for p in prot for l in lig)
        self.assertAlmostEqual(float(df[df["Residue"] == "GLY2"]["Min distance (Å)"].iloc[0]), round(dmin, 2), places=2)
        # GLY O (16.5,5.2,-3.0) to ligand N1 (16,5,-3): 0.54 Å polar pair -> candidate (<= 3.5 Å)
        self.assertEqual(df[df["Residue"] == "GLY2"]["H-bond candidate"].iloc[0], "yes")
        self.assertTrue(S.pocket_analysis(atoms, lig, cutoff=0.1).empty); self.assertTrue(S.pocket_analysis([], lig).empty)

    def test_ligand_detection_ignores_water_and_small_groups(self):
        d = S.detect_ligands(S.parse_pdb_atoms(PDB)); self.assertEqual([(x["resn"], x["chain"], x["n_atoms"]) for x in d], [("LIG", "A", 6)])


if __name__ == "__main__":
    unittest.main()
