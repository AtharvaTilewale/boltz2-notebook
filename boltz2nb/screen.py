"""Ligand screening: one protein target, many small molecules, ranked by Boltz-2's binding probability.

The screening notebook is the batch notebook with the choices taken away: the user gives a target and a list of molecules, and this
module turns them into a batch job list (one job per molecule, affinity on), checks the molecules before a GPU is spent on them, and
shows the ranking with a drawing of each structure. The running, resuming and ranking are the batch code (``boltz2nb.batch``).
"""
from __future__ import annotations

import csv
import html
import io
import re
from pathlib import Path
from typing import Any

import pandas as pd

from . import batch as B
from .affinity import MAX_HEAVY_ATOMS, TRAINED_MAX_HEAVY_ATOMS
from .ligand import _rdkit, depict_svg, describe_smiles
from .resources import current_gpu, memory_warnings
from .yaml_builder import ALPHABETS, SpecError

# Human carbonic anhydrase II (UniProt P00918, 260 residues): a small, well-studied enzyme whose inhibitors are sulfonamides.
EXAMPLE_TARGET_NAME = "carbonic_anhydrase_2"
EXAMPLE_TARGET = ("MSHHWGYGKHNGPEHWHKDFPIAKGERQSPVDIDTHTAKYDPSLKPLSVSYDQATSLRILNNGHAFNVEFDDSQDKAVLKGGPLDGTYRLIQFHFHWGSLDGQGSEHTVDKKKYAAELHL"
                  "VHWNTKYGDFGKAVQQPDGLAVLGIFLKVGSAKPGLQKVVDVLDSIKTKGKSADFTNFDPRGLLPESLDYWTYPGSLTTPPLLECVTWIVLKEPISVSSEQVLKFRKLNFNGEGEPEELM"
                  "VDNWRPAQPLKNRQIKASFK")
EXAMPLE_CONTROL = ("acetazolamide", "CC(=O)Nc1nnc(s1)S(N)(=O)=O")
# Sulfonamides are known to bind this enzyme; the rest are drug-like molecules that are not known to. A demonstration, not a benchmark.
EXAMPLE_COMPOUNDS = [
    ("benzenesulfonamide", "NS(=O)(=O)c1ccccc1"),
    ("methazolamide", "CC(=O)N=C1N(C)N=C(S1)S(N)(=O)=O"),
    ("aspirin", "CC(=O)Oc1ccccc1C(=O)O"),
    ("caffeine", "Cn1cnc2c1c(=O)n(C)c(=O)n2C"),
    ("ibuprofen", "CC(C)Cc1ccc(cc1)C(C)C(=O)O"),
    ("paracetamol", "CC(=O)Nc1ccc(O)cc1"),
]
SMILES_COLUMNS = ("smiles", "canonical_smiles", "isomeric_smiles", "smi", "ligand_smiles")
NAME_COLUMNS = ("name", "id", "compound", "compound_id", "molecule", "title", "chembl_id", "ligand_name")
CONTROL_PREFIX = "control_"


# ------------------------------------------------------------------------------------------------- the target
def parse_target(text: str) -> list[str]:
    """Protein chains from pasted text: one sequence, chains joined with ':', or FASTA (each record is a chain)."""
    text = str(text or "")
    if ">" in text:
        chains, current = [], []
        for line in text.splitlines():
            if line.startswith(">"):
                if current:
                    chains.append("".join(current))
                current = []
            else:
                current.append(line.strip())
        if current:
            chains.append("".join(current))
        raw = chains
    else:
        raw = text.replace("\n", ":").split(":")
    return [B.clean_sequence(c) for c in raw if B.clean_sequence(c)]


def check_target(text: str) -> dict[str, Any]:
    """What is wrong with (or worth knowing about) the target: ``chains``, ``residues``, ``problems`` (stop) and ``warnings`` (go on)."""
    chains = parse_target(text)
    problems: list[str] = []
    warnings: list[str] = []
    if not chains:
        problems.append("Paste the protein sequence of the target (letters only, chains of a complex joined with ':').")
    alphabet = ALPHABETS["protein"]
    for i, seq in enumerate(chains, 1):
        bad = sorted(set(seq) - alphabet)
        if bad:
            problems.append(f"Chain {i} contains characters that are not amino acids: {''.join(bad)}.")
        if len(seq) < 20:
            warnings.append(f"Chain {i} is only {len(seq)} residues long.")
    if len(chains) > 20:
        problems.append("A target of more than 20 chains is not supported here.")
    residues = sum(len(c) for c in chains)
    if not problems:
        warnings.extend(memory_warnings(residues, True, current_gpu()))
    return {"chains": chains, "residues": residues, "problems": problems, "warnings": warnings}


# ------------------------------------------------------------------------------------------------- the molecules
def _smiles_ok(token: str) -> bool:
    d = describe_smiles(token)
    return d["valid"] is True


def _smiles_likeness(token: str) -> int:
    return sum(token.count(c) for c in "()=#[]@/\\0123456789")


def parse_compounds(text: str) -> list[dict[str, str]]:
    """Molecules from pasted or uploaded text.

    Accepted: a table with a ``smiles`` column (CSV, TSV or semicolon-separated; an optional ``name`` or ``id`` column), or one molecule
    per line as ``SMILES name`` / ``name,SMILES`` / ``SMILES``. Lines starting with # are comments."""
    lines = [ln.strip() for ln in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    lines = [ln for ln in lines if ln and not ln.startswith("#")]
    if not lines:
        return []
    out: list[dict[str, str]] = []
    for delim in ("\t", ",", ";", " "):               # a header names a smiles column; the first separator that finds one is the file's
        if delim not in lines[0]:
            continue
        first = [t.strip().lower() for t in lines[0].split(delim)]
        column = next((c for c in SMILES_COLUMNS if c in first), None)
        if not column:
            continue
        reader = csv.DictReader(io.StringIO("\n".join(lines)), delimiter=delim)
        fields = {(f or "").strip().lower(): f for f in reader.fieldnames or []}
        name_col = next((fields[c] for c in NAME_COLUMNS if c in fields), None)
        for row in reader:
            smiles = (row.get(fields[column]) or "").strip()
            if smiles:
                out.append({"name": (row.get(name_col) or "").strip() if name_col else "", "smiles": smiles})
        return out
    if lines[0].strip().lower() in SMILES_COLUMNS:       # a one-column table: the header alone on the first line
        return [{"name": "", "smiles": ln} for ln in lines[1:]]
    for ln in lines:
        tokens = [t for t in re.split(r"[,\t ;]+", ln) if t]
        if len(tokens) == 1:
            out.append({"name": "", "smiles": tokens[0]})
            continue
        a, b = tokens[0], tokens[1]
        if _smiles_ok(a) != _smiles_ok(b):
            a_is_smiles = _smiles_ok(a)
        else:                                            # both or neither read as a molecule: the one with ring digits, brackets, bonds
            a_is_smiles = _smiles_likeness(a) >= _smiles_likeness(b)       # is the SMILES; SMILES first is the .smi convention
        out.append({"name": b, "smiles": a} if a_is_smiles else {"name": a, "smiles": b})
    return out


def _largest_fragment(smiles: str) -> str | None:
    kit = _rdkit()
    if kit is None:
        return None
    Chem = kit[0]
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None
    frags = Chem.GetMolFrags(mol, asMols=True)
    if len(frags) < 2:
        return None
    return Chem.MolToSmiles(max(frags, key=lambda m: m.GetNumHeavyAtoms()))


def _unique(name: str, seen: set[str]) -> str:
    base, k = name, 2
    while name in seen:
        name = f"{base}_{k}"
        k += 1
    seen.add(name)
    return name


def check_compounds(compounds: list[dict[str, str]], keep_largest_fragment: bool = True) -> pd.DataFrame:
    """One row per molecule: is it valid, how large, will it run (``include``) and why not (``note``)."""
    rows: list[dict[str, Any]] = []
    names: set[str] = set()
    seen_molecules: dict[str, str] = {}
    for i, c in enumerate(compounds, 1):
        name = _unique(B.slugify(c.get("name") or f"cpd_{i:03d}"), names)
        smiles = str(c.get("smiles", "")).strip()
        notes: list[str] = []
        include = False
        d = describe_smiles(smiles)
        if d["valid"] and d.get("n_fragments", 1) > 1 and keep_largest_fragment:
            main = _largest_fragment(smiles)
            if main:
                smiles, d = main, describe_smiles(main)
                notes.append("salt or counter-ion removed")
        n_heavy, weight = None, None
        if d["valid"] is False:
            notes.append(d["message"])
        elif d["valid"] is None:                  # RDKit is missing: only the typing checks were possible
            include = True
            notes.append("not checked (RDKit is missing)")
        else:
            n_heavy, weight = int(d["heavy_atoms"]), d["mol_weight"]
            key = d["canonical_smiles"]
            if key in seen_molecules:
                notes.append(f"same molecule as {seen_molecules[key]}, not run again")
            elif n_heavy > MAX_HEAVY_ATOMS:
                notes.append(f"{n_heavy} heavy atoms: more than the {MAX_HEAVY_ATOMS} the affinity module supports, not run")
            else:
                include = True
                seen_molecules[key] = name
                if n_heavy > TRAINED_MAX_HEAVY_ATOMS:
                    notes.append(f"{n_heavy} heavy atoms: above the {TRAINED_MAX_HEAVY_ATOMS} the affinity module was trained on")
                if d.get("message"):
                    notes.append(d["message"])
        rows.append({"name": name, "smiles": smiles, "valid": d["valid"], "include": include, "heavy_atoms": n_heavy,
                     "mol_weight": weight, "note": "; ".join(n for n in notes if n)})
    out = pd.DataFrame(rows, columns=["name", "smiles", "valid", "include", "heavy_atoms", "mol_weight", "note"])
    out["heavy_atoms"] = out["heavy_atoms"].astype("Int64")
    return out


def compounds_html(table: pd.DataFrame, limit: int = 40) -> str:
    """A grid of the molecules with their structure drawings, the ones that will not run marked."""
    cells = []
    for _, r in table.head(limit).iterrows():
        svg = depict_svg(r["smiles"], 150, 110) if r["valid"] else None
        colour = "inherit" if r["include"] else "#c0392b"
        note = f'<div style="font-size:11px;color:{colour};opacity:.85">{html.escape(str(r["note"]))}</div>' if r["note"] else ""
        cells.append(f'<div style="width:160px;border:1px solid rgba(128,128,128,.35);border-radius:8px;padding:6px">'
                     f'<div style="height:110px;display:flex;align-items:center;justify-content:center">{svg or "&mdash;"}</div>'
                     f'<div style="font-weight:600;font-size:12px;overflow-wrap:anywhere">{html.escape(str(r["name"]))}</div>{note}</div>')
    more = f'<p style="font-size:12px">... and {len(table) - limit} more.</p>' if len(table) > limit else ""
    return f'<div style="display:flex;flex-wrap:wrap;gap:8px">{"".join(cells)}</div>{more}'


def save_checked(table: pd.DataFrame, target_name: str, chains: list[str]) -> Path:
    """Remember the target and the checked molecules for the next steps of the notebook."""
    B.ensure_workspace()
    path = B.WORK_ROOT / "inputs" / "tables" / "screen_molecules_checked.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(path, index=False)
    B.save_state(screen_target_name=target_name, screen_chains=chains, screen_molecules=str(path))
    return path


def load_checked() -> tuple[str, list[str], pd.DataFrame]:
    """(target name, target chains, checked molecules) from the earlier steps; SpecError tells which step is missing."""
    state = B.load_state()
    if not state.get("screen_chains"):
        raise SpecError("No target yet. Run Step 2 first.")
    path = state.get("screen_molecules")
    if not path or not Path(path).is_file():
        raise SpecError("No molecules yet. Run Step 3 first.")
    table = pd.read_csv(path, keep_default_na=False)
    table["include"] = table["include"].astype(str).str.lower().eq("true")
    return str(state.get("screen_target_name") or "target"), list(state["screen_chains"]), table


# ------------------------------------------------------------------------------------------------- the job list
_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def write_screen_csv(target_name: str, chains: list[str], compounds: pd.DataFrame, msa_mode: str = "server",
                     control: tuple[str, str] | None = None, max_compounds: int = 0) -> Path:
    """The batch job list for the screen: one job per molecule that will run (the control first), affinity on for each."""
    if not chains:
        raise SpecError("No target sequence. Run the target step first.")
    if len(chains) >= len(_LETTERS):
        raise SpecError("Too many chains in the target.")
    todo = compounds[compounds["include"]]
    if max_compounds and int(max_compounds) > 0:
        todo = todo.head(int(max_compounds))
    if todo.empty and not control:
        raise SpecError("No molecule can be run: fix the molecules marked in the table above.")
    binder = _LETTERS[len(chains)]
    rows = []
    entries = ([(CONTROL_PREFIX + B.slugify(control[0]), control[1], "control")] if control else []) + \
        [(r["name"], r["smiles"], r["note"]) for _, r in todo.iterrows()]
    for name, smiles, note in entries:
        rows.append({"job_name": name, "protein_sequence": ":".join(chains), "ligand_smiles": smiles, "ligand_ccd": "",
                     "binder": binder, "affinity": "true", "msa_mode": msa_mode, "notes": note})
    B.ensure_workspace()
    path = B.WORK_ROOT / "inputs" / "tables" / f"screen_{B.slugify(target_name)}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    return path


# ------------------------------------------------------------------------------------------------- the ranking
def _ligand_smiles(yaml_path: str) -> str:
    import yaml
    try:
        doc = yaml.safe_load(Path(yaml_path).read_text()) or {}
    except Exception:  # noqa: BLE001
        return ""
    for s in doc.get("sequences", []) or []:
        if "ligand" in s:
            return str(s["ligand"].get("smiles") or "")
    return ""


def screen_results(manifest_path: str, metric: str = "affinity_probability_binary") -> tuple[pd.DataFrame, list[str]]:
    """(ranking of the finished jobs, notes on how far to trust it). Best first; the control is marked and not hidden."""
    summary = B.summarize_manifest(manifest_path)
    ranked = B.rank_results(summary, top_n=len(summary) or 1, metric=metric)
    if ranked.empty:
        return ranked, []
    manifest = pd.read_csv(manifest_path, dtype=str).fillna("").set_index("job_name")
    ranked = ranked.copy()
    ranked.insert(0, "rank", range(1, len(ranked) + 1))
    ranked["smiles"] = [_ligand_smiles(manifest.loc[j, "yaml_path"]) if j in manifest.index else "" for j in ranked["job_name"]]
    ranked["is_control"] = ranked["job_name"].str.startswith(CONTROL_PREFIX)
    flags = []
    for _, r in ranked.iterrows():
        f = []
        if r["is_control"]:
            f.append("control")
        if pd.notna(r.get("affinity_member_spread")) and r["affinity_member_spread"] >= 1:
            f.append("members disagree 10x")
        if str(r.get("build_warnings", "")):
            f.extend(w for w in str(r["build_warnings"]).split(B.WARN_SEP) if "heavy atoms" in w)
        flags.append("; ".join(f))
    ranked["flags"] = flags
    return ranked, B.ranking_notes(ranked, metric)


def control_summary(ranked: pd.DataFrame) -> str:
    """Where the known binder landed: the one check a screen has on itself."""
    ctrl = ranked[ranked["is_control"]] if "is_control" in ranked.columns else ranked.head(0)
    if ctrl.empty:
        return ""
    r = ctrl.iloc[0]
    name = str(r["job_name"])[len(CONTROL_PREFIX):]
    where = f"rank {int(r['rank'])} of {len(ranked)}"
    if pd.notna(r.get("percentile_in_target")) and len(ranked) > 1:
        where += f" ({int(r['percentile_in_target'])}th percentile)"
    verdict = ("ranked in the top third, as a known binder should" if r["rank"] <= max(1, round(len(ranked) / 3)) else
               "did not rank near the top: the ranking of the other molecules is less trustworthy for this target")
    return f"The control {name} ranked {where} and {verdict}."


def _td(content: str, bold: bool = False, small: bool = False) -> str:
    style = "padding:4px 8px;border-bottom:1px solid rgba(128,128,128,.25);vertical-align:middle"
    style += ";font-weight:700" if bold else ";font-weight:400"
    style += ";font-size:12px" if small else ""
    return f'<td style="{style}">{content}</td>'


def _num(row: pd.Series, key: str, digits: int = 2) -> str:
    v = row.get(key)
    return "&mdash;" if v is None or pd.isna(v) else f"{float(v):.{digits}f}"


def screen_table_html(ranked: pd.DataFrame, top_n: int = 30) -> str:
    """The ranking as an HTML table with a drawing of each molecule; works on light and dark backgrounds."""
    head = ("rank", "molecule", "name", "binding probability", "IC50 (uM)", "ligand ipTM", "percentile", "notes")
    rows = []
    for _, r in ranked.head(top_n).iterrows():
        svg = depict_svg(r["smiles"], 150, 100) if r.get("smiles") else None
        prob = r.get("affinity_probability_binary")
        bar = ""
        if prob is not None and not pd.isna(prob):
            width = max(0.0, min(1.0, float(prob))) * 110
            bar = (f'<div style="background:rgba(128,128,128,.25);border-radius:4px;width:110px;height:8px;margin-top:3px">'
                   f'<div style="background:#2a7de1;border-radius:4px;width:{width:.0f}px;height:8px"></div></div>')
        note = html.escape(str(r.get("flags", "")))
        if r.get("n_runs", 1) > 1 and not pd.isna(r.get("spread")):
            note += (" " if note else "") + html.escape(f"(spread {float(r['spread']):.2f} over {int(r['n_runs'])} runs)")
        bold = bool(r.get("is_control"))
        pct = r.get("percentile_in_target")
        rows.append("<tr>" + _td(str(int(r["rank"])), bold) + _td(svg or "") + _td(html.escape(str(r["job_name"])), bold)
                    + _td(_num(r, "affinity_probability_binary") + bar, bold) + _td(_num(r, "ic50_um", 1), bold)
                    + _td(_num(r, "ligand_iptm"), bold) + _td("&mdash;" if pct is None or pd.isna(pct) else f"{float(pct):.0f}", bold)
                    + _td(note, small=True) + "</tr>")
    th = "".join(f'<th style="text-align:left;padding:4px 8px;border-bottom:2px solid rgba(128,128,128,.5)">{h}</th>' for h in head)
    return f'<table style="border-collapse:collapse;font-size:13px"><thead><tr>{th}</tr></thead><tbody>{"".join(rows)}</tbody></table>'


def save_results_csv(ranked: pd.DataFrame, path: Path | str | None = None) -> Path:
    path = Path(path) if path else B.WORK_ROOT / "summaries" / "screen_ranking.csv"
    cols = ["rank", "job_name", "smiles", "affinity_probability_binary", "ic50_um", "affinity_pred_value", "confidence_score", "iptm",
            "ligand_iptm", "n_runs", "spread", "rank_in_target", "percentile_in_target", "flags"]
    path.parent.mkdir(parents=True, exist_ok=True)
    ranked[[c for c in cols if c in ranked.columns]].to_csv(path, index=False)
    return path


def timing_text(manifest_path: str) -> str:
    """Time used so far and a rough time left, from the jobs finished in this screen."""
    df = B.update_manifest_status(manifest_path)
    runtime = df["runtime_sec"] if "runtime_sec" in df.columns else pd.Series(index=df.index, dtype=float)
    done = pd.to_numeric(runtime[df["status"] == "COMPLETED"], errors="coerce").dropna()
    left = int((df["status"].isin(["PENDING", "RUNNING"]) & (df["validation"].fillna("") == "")).sum())
    if done.empty:
        return f"{left} molecule(s) to run."
    mean = float(done.mean())
    return f"{len(done)} done (about {mean / 60:.1f} min each on this GPU); {left} left, roughly {left * mean / 3600:.1f} h."
