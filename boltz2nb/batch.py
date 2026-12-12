"""Batch orchestration: manifests, validation, execution, metrics, export.

Public functions keep the names used by ``batch/Boltz2_Batch_v1_beta.ipynb``;
``scripts/batch_utils.py`` re-exports them for backward compatibility.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import traceback
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from . import __version__, msa_cache
from .analysis import load_job
from .diagnostics import diagnose_failure
from .paths import find_predictions_dir
from .resources import current_gpu, memory_warnings
from .run_params import DEFAULTS, apply_profile
from .runner import build_boltz_cmd, capture_run_context, run_boltz
from .yaml_builder import SpecError, build_yaml, dump_yaml, needs_msa_server, pop_warnings, simple_spec

WORK_ROOT = Path(os.environ.get("BOLTZ2NB_BATCH_ROOT", "/content/boltz_batch"))
SUBDIRS = ("inputs", "uploads", "manifests", "jobs", "yaml_jobs", "summaries", "exports", "logs")
JOB_STATES = ("PENDING", "RUNNING", "COMPLETED", "FAILED", "SKIPPED")
REQUIRED_CSV = ("job_name", "protein_sequence")
OPTIONAL_CSV = ("ligand_smiles", "ligand_ccd", "binder", "dna_sequence", "rna_sequence", "msa_mode", "msa_path",
                "template_file", "template_chain_id", "template_id", "affinity", "cyclic", "seed", "notes")
WARN_SEP = " || "      # warnings are kept in the job list as one text field; ordinary punctuation can occur inside a warning


def set_work_root(path: Path | str) -> Path:
    global WORK_ROOT
    WORK_ROOT = Path(path)
    return WORK_ROOT


def ensure_workspace() -> Path:
    for d in SUBDIRS:
        (WORK_ROOT / d).mkdir(parents=True, exist_ok=True)
    return WORK_ROOT


MAX_JOB_NAME = 80   # job names become folder and file names; keep well under the 255-byte filesystem limit


def slugify(name: str) -> str:
    """A job name that is safe as a folder name: ASCII letters, digits, ``_ . -``; never empty; never longer than MAX_JOB_NAME."""
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name).strip()).strip("_.")
    return (s[:MAX_JOB_NAME].rstrip("_.") or "job") if s else "job"


def clean_sequence(seq: str) -> str:
    return re.sub(r"\s+", "", str(seq or "")).upper()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_json(path: Path, obj: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, default=str))


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except Exception:
        return default


# ----------------------------------------------------------------- inputs
def make_example_csv(path: Path | None = None) -> Path:
    ensure_workspace()
    path = path or WORK_ROOT / "inputs" / "example_batch.csv"
    rows = [
        {"job_name": "apo_example", "protein_sequence": "MKTAYIAKQRQISFVKSHFSRQLEERLGLIEVQAPILSRVGDGTQDNLSGAEKAVQVKVKALPDAQFEVVHSLAKWKRQTLGQHDFSAGEGLYTHMKALRPDEDRLSPLHSVYVDQWDWERVMGDGERQFSTLKSTVEAIWAGIKATEAAVSEEFGLAPFLPDQIHFVHSQELLSRYPDLDAKGRERAIAKDLGAVFLVGIGGKLSDGHRHDVRAPDYDDWSTPSELGHAGLNGDILVWNPVLEDAFELSSMGIRVDADTLKHQLALTGDEDRLELEWHQALLRGEMPQTIGGGIGQSRLTMLLLQLPHIGQVQAGVWPAAVRESVPSLL",
         "ligand_smiles": "", "ligand_ccd": "", "binder": "", "msa_mode": "server", "affinity": "false"},
        {"job_name": "holo_example", "protein_sequence": "MKTAYIAKQRQISFVKSHFSRQLEERLGLIEVQAPILSRVGDGTQDNLSGAEKAVQVKVKALPDAQFEVVHSLAKWKRQTLGQHDFSAGEGLYTHMKALRPDEDRLSPLHSVYVDQWDWERVMGDGERQFSTLKSTVEAIWAGIKATEAAVSEEFGLAPFLPDQIHFVHSQELLSRYPDLDAKGRERAIAKDLGAVFLVGIGGKLSDGHRHDVRAPDYDDWSTPSELGHAGLNGDILVWNPVLEDAFELSSMGIRVDADTLKHQLALTGDEDRLELEWHQALLRGEMPQTIGGGIGQSRLTMLLLQLPHIGQVQAGVWPAAVRESVPSLL",
         "ligand_smiles": "CC(=O)Oc1ccccc1C(=O)O", "ligand_ccd": "", "binder": "B", "msa_mode": "server", "affinity": "true"},
        {"job_name": "dimer_example", "protein_sequence": "MKTAYIAKQRQISFVKSHFSRQLEERLGL:MKTAYIAKQRQISFVKSHFSRQLEERLGL",
         "ligand_smiles": "", "ligand_ccd": "", "binder": "", "msa_mode": "server", "affinity": "false"},
    ]
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    return path


def discover_uploads() -> dict[str, list[str]]:
    ensure_workspace()
    inv: dict[str, list[str]] = {}
    for sub in ("inputs", "inputs/tables", "inputs/yamls", "inputs/templates", "inputs/msas", "uploads", "yaml_jobs"):
        d = WORK_ROOT / sub
        if d.exists():
            files = sorted(str(f.relative_to(WORK_ROOT)) for f in d.iterdir() if f.is_file())
            if files:
                inv[sub] = files
    return inv


def save_uploaded_file(name: str, content: bytes, category: str = "uploads") -> str:
    ensure_workspace()
    sub = {"tables": "inputs/tables", "yamls": "inputs/yamls", "templates": "inputs/templates",
           "msas": "inputs/msas"}.get(category, "uploads")
    dest = WORK_ROOT / sub / Path(name).name
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(content if isinstance(content, (bytes, bytearray)) else str(content).encode())
    return str(dest)


def msa_cache_dir() -> Path:
    """Where server MSAs are kept for reuse: BOLTZ2NB_MSA_CACHE when set (e.g. on Drive), else inside the batch workspace."""
    return Path(os.environ.get("BOLTZ2NB_MSA_CACHE") or WORK_ROOT / "msa_cache")


def default_run_params() -> dict[str, Any]:
    p = dict(DEFAULTS)
    p.update({"skip_completed": True, "retry_failed": False, "continue_on_error": True, "reuse_msas": True})
    return p


def apply_run_profile(profile: str, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    p = apply_profile(profile, overrides)
    p.update({k: v for k, v in default_run_params().items() if k not in p})
    return p


def normalize_run_params(run_params: dict[str, Any]) -> dict[str, Any]:
    p = default_run_params()
    p.update(run_params or {})
    if str(p.get("output_format", "pdb")).lower() in ("cif", "mmcif"):
        p["output_format"] = "mmcif"
    else:
        p["output_format"] = "pdb"
    return p


def _truthy(v: Any) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "y")


def _cyclic_chains(raw: str, protein_ids: list[str]) -> set[str]:
    """Chains a CSV ``cyclic`` cell makes cyclic: ``true`` for every protein chain, or the chain letters (``B`` or ``A:B``)."""
    raw = (raw or "").strip()
    if not raw or raw.lower() in ("0", "false", "no", "n"):
        return set()
    if _truthy(raw):
        return set(protein_ids)
    wanted = {c.upper() for c in re.split(r"[\s,:;]+", raw) if c}
    unknown = sorted(wanted - set(protein_ids))
    if unknown:
        raise SpecError(f"cyclic names chain(s) {', '.join(unknown)} that are not protein chains of this job "
                        f"(protein chains: {', '.join(protein_ids)}). Use true, or chain letters such as B.")
    return wanted


def build_yaml_and_warnings_from_row(row: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """CSV row -> (Boltz schema dict, warnings about the job). Raises SpecError on bad input."""
    def get(k, default=""):
        v = row.get(k, default)
        return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()

    protein_chains = [clean_sequence(s) for s in get("protein_sequence").split(":") if clean_sequence(s)]
    if not protein_chains and not get("dna_sequence") and not get("rna_sequence"):
        raise SpecError("protein_sequence (or dna_sequence / rna_sequence) is required.")
    dna = [clean_sequence(s) for s in get("dna_sequence").split(":") if clean_sequence(s)]
    rna = [clean_sequence(s) for s in get("rna_sequence").split(":") if clean_sequence(s)]
    smiles, ccd = get("ligand_smiles"), get("ligand_ccd")
    msa_mode = (get("msa_mode") or "server").lower()
    msa_path = get("msa_path")
    msa = msa_path or ("empty" if msa_mode == "none" else None)
    explicit = get("affinity")
    affinity = _truthy(explicit) or (bool(get("binder")) and (bool(smiles) or bool(ccd)) and explicit == "")
    notes: list[str] = []
    if affinity and smiles and not _truthy(explicit):
        # affinity was only implied by the binder column: for a ligand Boltz refuses, keep the structure and drop the affinity
        from .affinity import MAX_HEAVY_ATOMS, heavy_atom_count
        n_heavy = heavy_atom_count(smiles)
        if dna or rna:
            affinity = False
            notes.append("Affinity was switched off: it is only available for a small-molecule ligand bound to a protein, not for "
                         "DNA or RNA. The structure is still predicted.")
        elif n_heavy is not None and n_heavy > MAX_HEAVY_ATOMS:
            affinity = False
            notes.append(f"Affinity was switched off: the ligand has {n_heavy} heavy atoms and Boltz-2 affinity supports at most "
                         f"{MAX_HEAVY_ATOMS}. The structure is still predicted.")
    payload = simple_spec(protein_chains, ligand_smiles=smiles or None, ligand_ccd=ccd or None,
                          affinity=affinity, msa=msa, dna=dna or None, rna=rna or None)
    binder = get("binder").upper()
    if binder and payload["sequences"] and payload["sequences"][-1]["type"] == "ligand":
        payload["sequences"][-1]["data"]["id"] = [binder]
        if affinity:
            payload["properties"]["affinity_binder"] = binder
    cyclic = _cyclic_chains(get("cyclic"), [s["data"]["id"][0] for s in payload["sequences"] if s["type"] == "protein"])
    for entry in payload["sequences"]:
        if entry["type"] == "protein" and entry["data"]["id"][0] in cyclic:
            entry["data"]["cyclic"] = True
    template_file = get("template_file")
    if template_file:
        payload["templates"] = [{"path": resolve_upload(template_file), "chain_id": get("template_chain_id"),
                                 "template_id": get("template_id")}]
    doc = build_yaml(payload)
    return doc, notes + pop_warnings(doc)


def build_yaml_from_row(row: dict[str, Any]) -> dict[str, Any]:
    """CSV row -> Boltz schema dict (raises SpecError on bad input)."""
    return build_yaml_and_warnings_from_row(row)[0]


def resolve_upload(name: str) -> str:
    """Accept absolute paths or bare filenames placed in uploads/ or inputs/."""
    p = Path(name)
    if p.is_absolute() and p.exists():
        return str(p)
    for sub in ("uploads", "inputs", "inputs/templates", "inputs/msas", "inputs/tables", "inputs/yamls"):
        cand = WORK_ROOT / sub / p.name
        if cand.exists():
            return str(cand)
    return str(p)


def _split_fasta_chain_sequences(text: str) -> list[str]:
    return [clean_sequence(s) for s in text.split(":") if clean_sequence(s)]


def build_manifest_from_fasta(fasta_path: str, manifest_name: str = "fasta_manifest", replicates: int = 1) -> Path:
    from Bio import SeqIO
    ensure_workspace()
    rows = []
    for rec in SeqIO.parse(fasta_path, "fasta"):
        chains = _split_fasta_chain_sequences(str(rec.seq))
        rows.append({"job_name": slugify(rec.id), "protein_sequence": ":".join(chains), "msa_mode": "server"})
    return _write_manifest(rows, manifest_name, source="fasta", replicates=replicates)


def build_manifest_from_csv(csv_path: str, manifest_name: str = "batch_manifest", replicates: int = 1) -> Path:
    ensure_workspace()
    df = pd.read_csv(csv_path, dtype=str).fillna("")
    missing = [c for c in REQUIRED_CSV if c not in df.columns]
    if missing:
        raise SpecError(f"CSV is missing required column(s): {missing}")
    return _write_manifest(df.to_dict("records"), manifest_name, source="csv", replicates=replicates)


def build_manifest_from_yaml_dir(yaml_dir: str, manifest_name: str = "yaml_manifest", replicates: int = 1) -> Path:
    ensure_workspace()
    rows = []
    for f in sorted(Path(yaml_dir).glob("*.y*ml")):
        rows.append({"job_name": slugify(f.stem), "yaml_source": str(f)})
    return _write_manifest(rows, manifest_name, source="yaml", replicates=replicates)


def extract_yaml_zip(zip_path: str) -> list[str]:
    ensure_workspace()
    dest = WORK_ROOT / "yaml_jobs"
    for old in dest.glob("*.y*ml"):      # a second ZIP must not inherit the jobs of the first one
        old.unlink()
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if n.lower().endswith((".yaml", ".yml")) and not n.startswith("__MACOSX")]
        for n in names:
            (dest / Path(n).name).write_bytes(z.read(n))
    return [str(dest / Path(n).name) for n in names]


def create_job_record(job_name: str, yaml_path: str, source: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    job_id = slugify(job_name)
    job_dir = WORK_ROOT / "jobs" / f"job_{job_id}"
    job_dir.mkdir(parents=True, exist_ok=True)
    rec = {"job_id": job_id, "job_name": job_name, "yaml_path": yaml_path, "source": source,
           "job_dir": str(job_dir), "output_dir": str(job_dir / "output"),
           "stdout_log": str(job_dir / "boltz.log"), "stderr_log": str(job_dir / "boltz.log"),
           "status_file": str(job_dir / "status.json"),
           "status": "PENDING", "created_at": now_iso(), "validation": ""}
    rec.update(extra or {})
    old = read_json(job_dir / "status.json", default=None)
    same = (isinstance(old, dict) and old.get("status") == "COMPLETED" and not rec.get("validation")
            and rec.get("yaml_sha1") and old.get("yaml_sha1") == rec["yaml_sha1"]
            and str(old.get("seed", "") or "") == str(rec.get("seed", "") or ""))
    if not same:
        # what is left in the output folder belongs to another input or seed, and Boltz reuses an existing prediction unless told to override
        shutil.rmtree(rec["output_dir"], ignore_errors=True)
    if same:
        # the same job built from the same input and seed already has its result (restored from Drive, or Step 2 run again): keep it;
        # the seed is not part of the YAML, so a changed seed must not keep the result of the old one
        paths = ("yaml_path", "job_dir", "output_dir", "stdout_log", "stderr_log", "status_file")
        keep = {k: v for k, v in (extra or {}).items() if k not in ("status", "validation")}
        rec = {**old, **{k: rec[k] for k in paths}, **keep}
    write_json(job_dir / "status.json", rec)
    return rec


def target_key(doc: dict[str, Any] | None) -> str:
    """A short id of the molecules a job is about (its protein, DNA and RNA chains, not its ligand): jobs of one screen share it."""
    parts = sorted(f"{etype}:{body.get('sequence', '')}" for s in (doc or {}).get("sequences", []) or []
                   for etype, body in s.items() if etype in ("protein", "dna", "rna") and isinstance(body, dict))
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:8] if parts else ""


def _seed_value(raw: Any) -> int | None:
    """The whole number in a seed cell (None when it is empty); text and fractions such as 1.5 are errors, never rounded."""
    s = "" if raw is None else str(raw).strip()
    if not s or s.lower() == "nan":
        return None
    try:
        number = float(s)
    except ValueError:
        raise SpecError(f"seed '{s}' is not a whole number.") from None
    if number != number or number in (float("inf"), float("-inf")) or number != int(number):
        raise SpecError(f"seed '{s}' is not a whole number.")
    return int(number)


def _clean_seed(raw: Any) -> str:
    value = _seed_value(raw)
    if value is None:
        return ""
    if not 0 <= value <= 2**32 - 1:
        raise SpecError(f"seed {value} is outside 0 to 4294967295.")
    return str(value)


def _with_replicates(rows: list[dict[str, Any]], n: int) -> list[dict[str, Any]]:
    """Every job n times with different seeds: the first keeps its name, the others are called <name>_seed<k>. They share ``replicate_of``.

    A job whose seed cannot be read is not repeated: it stays one job with its seed as written, so the check marks it invalid."""
    out: list[dict[str, Any]] = []
    for row in rows:
        base = slugify(row.get("job_name", ""))[:MAX_JOB_NAME - 12]
        try:
            first = _seed_value(row.get("seed")) or 0
        except SpecError:
            out.append({**row, "job_name": base, "replicate_of": base})
            continue
        for k in range(n):
            r = dict(row)
            r.update({"job_name": base if k == 0 else f"{base}_seed{first + k}", "seed": str(first + k), "replicate_of": base})
            out.append(r)
    return out


def _write_manifest(rows: list[dict[str, Any]], manifest_name: str, source: str, replicates: int = 1) -> Path:
    if int(replicates or 1) > 1:
        rows = _with_replicates(rows, int(replicates))
    records = []
    seen = set()
    for row in rows:
        name = slugify(row.get("job_name", "")) or f"job_{len(records) + 1}"
        if name in seen:
            raise SpecError(f"Duplicate job_name '{name}' in input.")
        seen.add(name)
        job_dir = WORK_ROOT / "jobs" / f"job_{name}"
        job_dir.mkdir(parents=True, exist_ok=True)
        yaml_path = job_dir / f"{name}.yaml"
        validation, seed, target, warnings = "", "", "", []
        try:
            seed = _clean_seed(row.get("seed", ""))
            if source == "yaml":
                doc = yaml.safe_load(Path(row["yaml_source"]).read_text())
                yaml_path.write_text(yaml.safe_dump(doc, sort_keys=False))
            else:
                doc, warnings = build_yaml_and_warnings_from_row(row)
                yaml_path.write_text(dump_yaml(doc))
            target = target_key(doc)
        except (SpecError, Exception) as e:  # noqa: BLE001
            validation = f"{type(e).__name__}: {e}"
        extra = {k: row.get(k, "") for k in ("msa_mode", "notes", "binder", "replicate_of")}
        extra.update({"validation": validation, "seed": seed, "target": target, "build_warnings": WARN_SEP.join(warnings)})
        if not validation:
            extra["yaml_sha1"] = hashlib.sha1(yaml_path.read_bytes()).hexdigest()
        if validation:
            extra["status"] = "FAILED"
            extra["diagnostic"] = {"likely_cause": "Input validation failed.", "suggested_fix": validation}
        records.append(create_job_record(name, str(yaml_path), source, extra))
    path = WORK_ROOT / "manifests" / f"{manifest_name}.csv"
    pd.DataFrame(records).to_csv(path, index=False)
    return path


# ----------------------------------------------------------------- validation
def validate_yaml_job(yaml_path: str) -> list[str]:
    problems: list[str] = []
    try:
        doc = yaml.safe_load(Path(yaml_path).read_text())
    except Exception as e:  # noqa: BLE001
        return [f"YAML parse error: {e}"]
    if not isinstance(doc, dict) or "sequences" not in doc:
        return ["YAML has no 'sequences' key."]
    ids = []
    for s in doc.get("sequences", []):
        if not isinstance(s, dict) or len(s) != 1:
            problems.append("Each sequence entry must have exactly one entity key.")
            continue
        (etype, body), = s.items()
        cid = body.get("id")
        cids = cid if isinstance(cid, list) else [cid]
        ids.extend(cids)
        if etype in ("protein", "dna", "rna") and not body.get("sequence"):
            problems.append(f"{etype} {cids} has no sequence.")
        if etype == "ligand" and bool(body.get("smiles")) == bool(body.get("ccd")):
            problems.append(f"ligand {cids} needs exactly one of smiles/ccd.")
        msa = body.get("msa")
        if msa and msa != "empty" and not Path(str(msa)).exists():
            problems.append(f"MSA file not found: {msa}")
    if len(ids) != len(set(ids)):
        problems.append("Duplicate chain IDs.")
    for t in doc.get("templates", []) or []:
        p = t.get("cif") or t.get("pdb")
        if p and not Path(p).exists():
            problems.append(f"Template file not found: {p}")
    for prop in doc.get("properties", []) or []:
        binder = (prop.get("affinity") or {}).get("binder")
        if binder and binder not in ids:
            problems.append(f"Affinity binder {binder} is not a chain.")
    from .affinity import affinity_issues
    problems.extend(affinity_issues(doc)[0])
    return problems


def validate_manifest(manifest_path: str) -> pd.DataFrame:
    df = pd.read_csv(manifest_path, dtype=str).fillna("")
    out = []
    for _, row in df.iterrows():
        probs = [row["validation"]] if row.get("validation") else validate_yaml_job(row["yaml_path"])
        out.append({"job_name": row["job_name"], "valid": not probs, "issue_count": len(probs), "problems": "; ".join(probs)})
    rep = pd.DataFrame(out, columns=["job_name", "valid", "issue_count", "problems"])
    rep.to_csv(WORK_ROOT / "summaries" / "validation_report.csv", index=False)
    return rep


def preflight_manifest(manifest_path: str, run_params: dict[str, Any] | None = None) -> pd.DataFrame:
    run_params = normalize_run_params(run_params or {})
    df = pd.read_csv(manifest_path, dtype=str).fillna("")
    rows = []
    for _, row in df.iterrows():
        warn = []
        issues = [row["validation"]] if row.get("validation") else validate_yaml_job(row["yaml_path"])
        try:
            doc = yaml.safe_load(Path(row["yaml_path"]).read_text()) or {}
        except Exception:
            doc = {}
        n_res = sum(len(s[k].get("sequence", "")) * len(s[k].get("id", []) if isinstance(s[k].get("id"), list) else [1])
                    for s in doc.get("sequences", []) for k in s if k in ("protein", "dna", "rna"))
        has_ligand = any("ligand" in s for s in doc.get("sequences", []) or [])
        warn.extend(memory_warnings(n_res, has_ligand, current_gpu()))
        if run_params.get("diffusion_samples", 1) > 1 and n_res > 800:
            warn.append("Multiple diffusion samples on a large complex - consider max_parallel_samples=1.")
        if str(row.get("msa_mode", "")).lower() == "none":
            warn.append("single-sequence mode: expect lower accuracy.")
        from .affinity import affinity_issues
        for w in [w for w in str(row.get("build_warnings", "")).split(WARN_SEP) if w] + affinity_issues(doc)[1]:
            if w not in warn:
                warn.append(w)
        rows.append({"job_name": row["job_name"], "polymer_residues": n_res, "issue_count": len(issues),
                     "warning_count": len(warn), "ready_to_run": not issues, "issues": "; ".join(issues),
                     "warnings": "; ".join(warn)})
    rep = pd.DataFrame(rows, columns=["job_name", "polymer_residues", "issue_count", "warning_count", "ready_to_run", "issues", "warnings"])
    rep.to_csv(WORK_ROOT / "summaries" / "preflight_report.csv", index=False)
    return rep


# ----------------------------------------------------------------- execution
def update_manifest_status(manifest_path: str) -> pd.DataFrame:
    df = pd.read_csv(manifest_path, dtype=str).fillna("")
    rows = []
    for _, row in df.iterrows():
        status = read_json(Path(row["job_dir"]) / "status.json", default=dict(row))
        merged = dict(row)
        merged.update({k: v for k, v in status.items() if not isinstance(v, (dict, list))})
        rows.append(merged)
    out = pd.DataFrame(rows)
    out.to_csv(manifest_path, index=False)
    return out


def _collect_metrics(job_output_dir: Path) -> dict[str, Any]:
    pred = find_predictions_dir(job_output_dir)
    metrics: dict[str, Any] = {"model_path": None, "predictions_dir": str(pred) if pred else None}
    if not pred:
        return metrics
    try:
        job = load_job(pred)
    except Exception as e:  # noqa: BLE001
        metrics["metrics_error"] = str(e)
        return metrics
    best = job.best
    metrics["model_path"] = str(best.structure_path)
    metrics["model_format"] = best.structure_path.suffix.lstrip(".")
    for k in ("confidence_score", "ptm", "iptm", "ligand_iptm", "protein_iptm", "complex_plddt",
              "complex_iplddt", "complex_pde", "complex_ipde"):
        metrics[k] = best.confidence.get(k)
    metrics["mean_plddt"] = float(best.plddt.mean())
    metrics["n_models"] = len(job.models)
    ens = job.ensemble_summary()
    if "confidence_score" in ens:
        metrics["confidence_score_sd"] = ens["confidence_score"]["sd"]
    ipae = best.interface_pae()
    if ipae:
        metrics["min_interface_pae"] = min(ipae.values())
    aff = job.affinity_summary()
    if aff:
        metrics["affinity_pred_value"] = aff["log10_ic50_um"]
        metrics["affinity_probability_binary"] = aff["binding_probability"]
        metrics["ic50_um"] = aff["ic50_um"]
        metrics["affinity_member_spread"] = aff["member_spread"]
    return metrics


def capture_batch_context(run_params: dict[str, Any]) -> Path:
    import platform
    import sys

    from .runner import gpu_info
    ctx = {"boltz2nb_version": __version__, "python": sys.version.split()[0], "platform": platform.platform(),
           "timestamp_utc": now_iso(), "run_params": run_params, **gpu_info()}
    path = WORK_ROOT / "run_context.json"
    write_json(path, ctx)
    return path


SIGNATURE_KEYS = ("recycling_steps", "sampling_steps", "diffusion_samples", "use_potentials", "max_msa_seqs", "method",
                  "affinity_mw_correction", "output_format")


def run_signature(params: dict[str, Any]) -> dict[str, Any]:
    """The settings that change a result; stored with each finished job so a later run can tell it used other settings."""
    return {k: params.get(k) for k in SIGNATURE_KEYS}


def run_single_job(job: dict[str, Any], run_params: dict[str, Any], on_line=None) -> dict[str, Any]:
    job_dir, out_dir = Path(job["job_dir"]), Path(job["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    status = read_json(job_dir / "status.json", default=dict(job))
    status.update({"status": "RUNNING", "started_at": now_iso()})
    write_json(job_dir / "status.json", status)
    yaml_path = Path(job["yaml_path"])
    msa_mode = str(job.get("msa_mode", "server") or "server").lower()
    run_params = normalize_run_params(run_params)
    seed = str(job.get("seed", "") or "").strip()
    if seed:
        run_params = dict(run_params, seed=int(float(seed)))      # a job's own seed (a replicate, or a seed column) beats the run's
    status["run_signature"] = run_signature(run_params)
    cache = msa_cache_dir()
    if msa_mode != "none" and run_params.get("reuse_msas", True):
        # jobs that share a protein sequence (a ligand screen against one target) ask the MSA server once, not once per job
        _applied, notes = msa_cache.apply_cache(yaml_path, cache)
        status["msa_cache"] = notes[0] if notes else ""
    use_server = (msa_mode != "none") and needs_msa_server(yaml_path.read_text())
    cmd = build_boltz_cmd(yaml_path, out_dir, run_params, use_msa_server=use_server)
    status["command"] = " ".join(cmd)
    write_json(job_dir / "status.json", status)
    write_json(job_dir / "run_context.json", capture_run_context(run_params, cmd, yaml_path))
    res = run_boltz(cmd, job_dir / "boltz.log", on_line=on_line)
    status.update({"runtime_sec": res["runtime_sec"], "return_code": res["return_code"], "finished_at": now_iso()})
    if res["return_code"] == 0:
        status["status"] = "COMPLETED"
        status.update(_collect_metrics(out_dir))
        if use_server and run_params.get("reuse_msas", True):
            try:
                msa_cache.store(yaml_path, out_dir, cache)
            except OSError:
                pass                            # a cache that cannot be written only costs a server query next time
    else:
        status["status"] = "FAILED"
        status["diagnostic"] = diagnose_failure(Path(res["log_path"]).read_text(), return_code=res["return_code"])
    write_json(job_dir / "status.json", status)
    return status


def run_manifest(manifest_path: str, run_params: dict[str, Any] | None = None, max_jobs: int | None = None,
                 verbose: bool = True, on_line=None, drive_sync: bool | None = None) -> pd.DataFrame:
    """Run the jobs of a manifest one by one. With Drive progress switched on (``enable_drive_sync``), every finished job is copied to
    Drive straight away, so a disconnected runtime loses at most the job that was running."""
    run_params = normalize_run_params(run_params or {})
    from .runner import gpu_problem
    no_gpu = gpu_problem(run_params)
    if no_gpu:
        raise RuntimeError(no_gpu + " No job was started.")
    capture_batch_context(run_params)
    df = update_manifest_status(manifest_path)
    skip_completed = bool(run_params.get("skip_completed", True))
    retry_failed = bool(run_params.get("retry_failed", False))
    syncing = (drive_dir() is not None) if drive_sync is None else bool(drive_sync)

    def runnable(status: str, validation: str) -> bool:
        if validation:
            return False
        if status == "COMPLETED" and skip_completed:
            return False
        if status == "FAILED" and not retry_failed:
            return False
        return True

    todo = [dict(r) for _, r in df.iterrows() if runnable(str(r.get("status", "PENDING")), str(r.get("validation", "")))]
    if skip_completed and verbose:
        sig = run_signature(run_params)
        other = [r["job_name"] for _, r in df.iterrows() if r.get("status") == "COMPLETED"
                 and (read_json(Path(r["job_dir"]) / "status.json", default={}).get("run_signature") or sig) != sig]
        if other:
            print(f"[i] {len(other)} finished job(s) were run with other settings and are kept as they are. "
                  "Tick RERUN_COMPLETED to run them again with the current settings.", flush=True)
    if max_jobs is not None:
        todo = todo[: int(max_jobs)]
    if verbose:
        print(f"Run started: {len(df)} job(s) in manifest, {len(todo)} to run", flush=True)
    for i, job in enumerate(todo, 1):
        name = job["job_name"]
        if verbose:
            print(f"[{i}/{len(todo)}] {name} ...", flush=True)
        job_params = dict(run_params, override=True) if str(job.get("status")) == "COMPLETED" else run_params   # Boltz skips existing results otherwise
        try:
            result = run_single_job(job, job_params, on_line=on_line)
        except Exception as e:  # noqa: BLE001
            result = read_json(Path(job["job_dir"]) / "status.json", default=job)
            result.update({"status": "FAILED", "return_code": -999, "error": str(e),
                           "traceback": traceback.format_exc(limit=5)})
            write_json(Path(job["job_dir"]) / "status.json", result)
            if not bool(run_params.get("continue_on_error", True)):
                break
        if verbose:
            print(f"    -> {result.get('status')} ({result.get('runtime_sec', '?')} s)", flush=True)
        if syncing:
            problem = sync_to_drive(job["job_name"], manifest_path)
            if problem and verbose:
                print(f"    [!] Could not save to Drive: {problem}", flush=True)
    out = update_manifest_status(manifest_path)
    if syncing:
        problem = sync_to_drive(None, manifest_path)
        if verbose:
            print("[✔] Progress saved to Google Drive." if not problem else f"[!] Could not save to Drive: {problem}", flush=True)
    return out


# ----------------------------------------------------------------- reporting
RANK_METRICS = {"confidence_score": False, "iptm": False, "ptm": False, "complex_plddt": False, "mean_plddt": False,
                "ligand_iptm": False, "affinity_probability_binary": False, "affinity_pred_value": True,
                "complex_pde": True, "min_interface_pae": True}  # value: ascending?


def summarize_manifest(manifest_path: str) -> pd.DataFrame:
    df = update_manifest_status(manifest_path)
    cols = ["job_name", "status", "runtime_sec", "n_models", "confidence_score", "confidence_score_sd", "ptm", "iptm",
            "ligand_iptm", "complex_plddt", "mean_plddt", "min_interface_pae", "affinity_probability_binary",
            "affinity_pred_value", "ic50_um", "affinity_member_spread", "model_path", "validation", "target", "replicate_of",
            "seed", "build_warnings"]
    for c in cols:
        if c not in df.columns:
            df[c] = None
    if "model_format" not in df.columns:
        df["model_format"] = ""
    out = df[cols + ["model_format"]].copy()
    for c in cols[2:16]:
        out[c] = pd.to_numeric(out[c], errors="coerce")
    for c in ("target", "replicate_of", "seed", "build_warnings"):
        out[c] = out[c].fillna("").astype(str)
    metric = _auto_metric(out)
    out.insert(2, "rank_metric", metric)
    out.insert(3, "rank_direction", "asc" if RANK_METRICS.get(metric, False) else "desc")
    out.to_csv(WORK_ROOT / "summaries" / "batch_results_summary.csv", index=False)
    return out


def _auto_metric(df: pd.DataFrame) -> str:
    """Affinity probability when any job has it, else interface ipTM, else confidence."""
    for m in ("affinity_probability_binary", "iptm", "confidence_score"):
        if m in df.columns and pd.to_numeric(df[m], errors="coerce").notna().any():
            return m
    return "confidence_score"


def _collapse_replicates(df: pd.DataFrame, metric: str) -> pd.DataFrame:
    """One row per job: replicate runs (same job, different seeds) become their mean, with the spread between the runs."""
    asc = RANK_METRICS[metric]
    df = df.copy()
    rep = df["replicate_of"].fillna("") if "replicate_of" in df.columns else pd.Series("", index=df.index)
    df["_key"] = rep.where(rep != "", df["job_name"])
    rows = []
    for key, group in df.groupby("_key", sort=False):
        group = group.sort_values(metric, ascending=asc)
        row = group.iloc[0].copy()
        row["best_run"] = row["job_name"]
        row["job_name"] = key
        row[metric] = group[metric].mean()
        row["n_runs"] = len(group)
        row["spread"] = float(group[metric].max() - group[metric].min()) if len(group) > 1 else float("nan")
        rows.append(row)
    return pd.DataFrame(rows).drop(columns="_key").infer_objects().reset_index(drop=True)


def rank_results(summary_df: pd.DataFrame, top_n: int = 10, status_filter: str = "COMPLETED",
                 metric: str = "confidence_score") -> pd.DataFrame:
    """The best ``top_n`` jobs by ``metric``. Replicates of one job are averaged (``n_runs``, ``spread``); when the jobs have different
    targets, ``rank_in_target`` and ``percentile_in_target`` (100 = best of its target) say how a job stands among the jobs of its own."""
    if metric in (None, "", "auto"):
        metric = _auto_metric(summary_df)
    if metric not in RANK_METRICS:
        raise ValueError(f"metric must be one of {sorted(RANK_METRICS)} or 'auto'")
    df = summary_df if status_filter in (None, "", "ALL") else summary_df[summary_df["status"] == status_filter]
    if metric not in df.columns:
        return df.head(0)
    df = df.dropna(subset=[metric])
    if df.empty:
        return df.reset_index(drop=True)
    asc = RANK_METRICS[metric]
    df = _collapse_replicates(df, metric)
    if "target" in df.columns and (df["target"].fillna("") != "").any():
        group = df.groupby("target")[metric]
        df["rank_in_target"] = group.rank(ascending=asc, method="min")
        size = group.transform("size")
        df["percentile_in_target"] = ((size - df["rank_in_target"]) / (size - 1).where(size > 1) * 100).round(0)
        df.loc[df["target"].fillna("") == "", ["rank_in_target", "percentile_in_target"]] = float("nan")
    return df.sort_values(metric, ascending=asc, kind="stable").head(top_n).reset_index(drop=True)


def ranking_notes(ranked: pd.DataFrame, metric: str) -> list[str]:
    """Plain sentences on how far this ranking can be trusted: what the metric means, mixed targets, ties within the seed spread."""
    notes: list[str] = []
    if ranked.empty:
        return notes
    if metric == "affinity_probability_binary":
        notes.append("Binding probability separates likely binders from non-binders. Rank within one target; it is not a measured affinity.")
    elif metric in ("affinity_pred_value", "ic50_um"):
        notes.append("The predicted IC50 is only meaningful for ordering related compounds bound to the same target; "
                     "for finding binders in a library use the binding probability.")
    if "target" in ranked.columns:
        n_targets = ranked["target"].replace("", pd.NA).dropna().nunique()
        if n_targets > 1:
            notes.append(f"These jobs have {n_targets} different targets. Affinity scores are not comparable between targets: "
                         "read percentile_in_target, not the overall order.")
    runs = ranked["n_runs"] if "n_runs" in ranked.columns else pd.Series(1, index=ranked.index)
    if (runs > 1).any():
        spread = ranked["spread"].fillna(0).to_numpy()
        vals = ranked[metric].to_numpy()
        ties = sum(1 for i in range(len(ranked) - 1) if abs(vals[i] - vals[i + 1]) < max(spread[i], spread[i + 1]))
        if ties:
            notes.append(f"{ties} neighbouring pair(s) differ by less than the spread between their runs (spread column): treat them as tied.")
    elif metric in ("affinity_probability_binary", "affinity_pred_value", "ic50_um"):
        notes.append("Each job was run once. Predictions vary with the random seed; run replicates in Step 3 to see how much the order changes.")
    if "affinity_member_spread" in ranked.columns:
        wide = int((pd.to_numeric(ranked["affinity_member_spread"], errors="coerce") >= 1).sum())
        if wide:
            notes.append(f"{wide} job(s) show at least a 10-fold difference between the two affinity ensemble members: their value is uncertain.")
    return notes


def failure_diagnostics_table(manifest_path: str) -> pd.DataFrame:
    df = pd.read_csv(manifest_path, dtype=str).fillna("")
    rows = []
    for _, row in df.iterrows():
        st = read_json(Path(row["job_dir"]) / "status.json", default={})
        if st.get("status") == "FAILED" or row.get("validation"):
            d = st.get("diagnostic") or {}
            rows.append({"job_name": row["job_name"], "return_code": st.get("return_code"),
                         "likely_cause": d.get("likely_cause", ""), "suggested_fix": d.get("suggested_fix", ""),
                         "log": st.get("stdout_log", "")})
    out = pd.DataFrame(rows, columns=["job_name", "return_code", "likely_cause", "suggested_fix", "log"])
    out.to_csv(WORK_ROOT / "summaries" / "failure_diagnostics.csv", index=False)
    return out


def create_export_zip(manifest_path: str, export_name: str = "boltz_batch_export") -> Path:
    ensure_workspace()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = WORK_ROOT / "exports" / f"{export_name}_{stamp}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for sub in ("manifests", "jobs", "summaries"):
            for f in (WORK_ROOT / sub).rglob("*"):
                if f.is_file():
                    z.write(f, f.relative_to(WORK_ROOT))
        ctx = WORK_ROOT / "run_context.json"
        if ctx.exists():
            z.write(ctx, ctx.name)
    return zip_path


def progress_table(manifest_path: str) -> pd.DataFrame:
    df = update_manifest_status(manifest_path)
    return df["status"].value_counts().rename_axis("status").reset_index(name="jobs")


def manifest_overview(manifest_path: str) -> dict[str, Any]:
    df = update_manifest_status(manifest_path)
    return {"manifest": manifest_path, "jobs": len(df), **df["status"].value_counts().to_dict()}


# ----------------------------------------------------------------- notebook helpers
# Used by batch/Boltz2_Batch_v1_beta.ipynb so that its cells stay short: finding inputs, picking the run settings,
# remembering the current job list between steps, and showing one job's result or log.
INPUT_SUFFIXES = {".csv": "csv", ".fasta": "fasta", ".fa": "fasta", ".faa": "fasta", ".fas": "fasta", ".zip": "yaml_zip"}
INPUT_HELP = "a .csv table, a .fasta file, a .zip of YAML files, or a folder of YAML files"


def input_kind(path: Path | str) -> str:
    """csv, fasta, yaml_zip or yaml_dir, from the file extension (or a folder)."""
    p = Path(path)
    if p.is_dir():
        return "yaml_dir"
    kind = INPUT_SUFFIXES.get(p.suffix.lower())
    if not kind:
        raise SpecError(f"Don't know how to read '{p.name}'. Use {INPUT_HELP}.")
    return kind


def _search_roots(extra: tuple[Path, ...] = ()) -> list[Path]:
    roots = [Path.cwd(), WORK_ROOT / "inputs" / "tables", WORK_ROOT / "uploads", WORK_ROOT / "inputs", WORK_ROOT,
             Path("/content"), *extra]
    drive = Path(load_state().get("drive_dir") or "")
    if str(drive) not in ("", ".") and drive.is_dir():
        roots.append(drive)
    out, seen = [], set()
    for r in roots:
        if str(r) not in seen and r.is_dir():
            out.append(r)
            seen.add(str(r))
    return out


def find_input(raw: str, extra_roots: tuple[Path, ...] = ()) -> Path:
    """An input given as an absolute path, a path relative to the usual folders, or a bare file name anywhere under them."""
    q = str(raw or "").strip()
    if not q:
        raise SpecError(f"No input given. Upload {INPUT_HELP}, or type its path.")
    p = Path(q).expanduser()
    if p.is_absolute():
        if p.exists():
            return p.resolve()
        raise SpecError(f"'{q}' does not exist.")
    roots = _search_roots(tuple(Path(r) for r in extra_roots))
    for r in roots:
        if (r / p).exists():
            return (r / p).resolve()
    for r in roots:
        if r == Path("/content"):
            continue                       # /content holds the whole workspace and Drive; its children are searched above
        try:
            hit = next((h for h in r.rglob(p.name) if h.exists()), None)
        except OSError:
            hit = None
        if hit:
            return hit.resolve()
    raise SpecError(f"Could not find '{q}'. Upload it in this step, or give its full path (for a Drive file: /content/drive/MyDrive/...).")


def pick_job_file(paths: list[str]) -> str:
    """Of the files just uploaded, the one that lists the jobs (templates and MSA files can come with it)."""
    jobs = [p for p in paths if Path(p).suffix.lower() in INPUT_SUFFIXES]
    if not jobs:
        raise SpecError(f"None of the uploaded files lists jobs. Upload {INPUT_HELP} (templates and .a3m files can come with it).")
    if len(jobs) > 1:
        raise SpecError("More than one job file was uploaded: " + ", ".join(Path(p).name for p in jobs) + ". Upload one at a time.")
    return jobs[0]


def build_manifest_auto(path: Path | str, manifest_name: str = "batch_manifest", replicates: int = 1) -> Path:
    """Build the job list from any supported input, choosing the reader from the file type. ``replicates`` runs every job that many times."""
    kind = input_kind(path)
    if kind == "csv":
        return build_manifest_from_csv(str(path), manifest_name=manifest_name, replicates=replicates)
    if kind == "fasta":
        return build_manifest_from_fasta(str(path), manifest_name=manifest_name, replicates=replicates)
    if kind == "yaml_zip":
        files = extract_yaml_zip(str(path))
        if not files:
            raise SpecError(f"No .yaml files inside {Path(path).name}.")
        return build_manifest_from_yaml_dir(str(Path(files[0]).parent), manifest_name=manifest_name, replicates=replicates)
    if not list(Path(path).glob("*.y*ml")):
        raise SpecError(f"No .yaml files in the folder {path}.")
    return build_manifest_from_yaml_dir(str(path), manifest_name=manifest_name, replicates=replicates)


PROFILE_CHOICES = ("fast", "balanced", "scientific", "custom")


def batch_run_params(profile: str, custom: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    """Run settings for the batch: the chosen profile as it is, or (profile 'custom') balanced with the user's own values.

    Values in ``custom`` are used only for the custom profile, so picking 'fast' or 'scientific' really changes the run.
    """
    from .run_params import validate_run_params
    key = (profile or "balanced").strip().lower()
    if key not in PROFILE_CHOICES:
        raise ValueError(f"Unknown profile '{profile}'. Choose from {', '.join(PROFILE_CHOICES)}.")
    p = apply_run_profile("balanced", custom) if key == "custom" else apply_run_profile(key)
    p.update(extra)
    p = normalize_run_params(p)
    problems = validate_run_params(p)
    if problems:
        raise ValueError("Invalid run settings:\n  - " + "\n  - ".join(problems))
    return p


def _state_path() -> Path:
    return WORK_ROOT / "workspace_state.json"


def load_state() -> dict[str, Any]:
    st = read_json(_state_path(), default={})
    return st if isinstance(st, dict) else {}


def save_state(**values: Any) -> dict[str, Any]:
    st = load_state()
    st.update(values)
    write_json(_state_path(), st)
    return st


def current_manifest() -> str:
    """The job list built in Step 2 (remembered in workspace_state.json), else the newest one on disk."""
    m = load_state().get("manifest")
    if m and Path(m).is_file():
        return str(m)
    found = sorted((WORK_ROOT / "manifests").glob("*.csv"), key=lambda f: f.stat().st_mtime)
    if not found:
        raise SpecError("No job list yet. Run Step 2 first.")
    return str(found[-1])


def save_run_params(params: dict[str, Any]) -> Path:
    path = WORK_ROOT / "run_params_batch.json"
    write_json(path, params)
    return path


def load_run_params() -> dict[str, Any]:
    p = read_json(WORK_ROOT / "run_params_batch.json", default=None)
    if not p:
        raise SpecError("No run settings yet. Run Step 3 first.")
    return p


def _job_row(manifest_path: str, job_name: str) -> dict[str, Any]:
    df = pd.read_csv(manifest_path, dtype=str).fillna("")
    hit = df[df["job_name"] == job_name]
    if hit.empty:
        names = ", ".join(df["job_name"].head(15))
        raise SpecError(f"No job called '{job_name}'. Jobs: {names}{' ...' if len(df) > 15 else ''}")
    return dict(hit.iloc[0])


def log_tail(manifest_path: str, job_name: str, lines: int = 60) -> str:
    """The end of a job's Boltz log, where the error is (progress-bar lines dropped)."""
    row = _job_row(manifest_path, job_name)
    log = Path(row.get("stdout_log") or Path(row["job_dir"]) / "boltz.log")
    if not log.is_file():
        return "[no log yet: the job has not run]"
    text = log.read_text(errors="replace").replace("\r", "\n")
    kept = [ln for ln in text.splitlines() if ln.strip() and not re.search(r"\d+%\|", ln)]
    return "\n".join(kept[-lines:])


def job_result_html(manifest_path: str, job_name: str = "", metric: str = "auto") -> tuple[str, str]:
    """(job name, HTML result card with headline numbers and the 3-D structure) for one completed job.

    With no job name, the best job by ``metric`` is shown.
    """
    from .analysis import summary_dict
    from .report import structure_text
    from .ui.results import render_result_card

    summary = summarize_manifest(manifest_path)
    done = summary[summary["status"] == "COMPLETED"]
    if done.empty:
        raise SpecError("No completed job yet. Run Step 4 first.")
    if not job_name:
        ranked = rank_results(summary, top_n=1, metric=metric)
        top = (ranked if len(ranked) else done).iloc[0]
        job_name = str(top["best_run"] if "best_run" in top.index and top["best_run"] else top["job_name"])
    row = _job_row(manifest_path, job_name)
    st = read_json(Path(row["job_dir"]) / "status.json", default={})
    if st.get("status") != "COMPLETED":
        raise SpecError(f"'{job_name}' has status {st.get('status', 'PENDING')}; only completed jobs have a result. See Step 7 for failed jobs.")
    pred = find_predictions_dir(Path(row["output_dir"]))
    if not pred:
        raise SpecError(f"No predictions folder for '{job_name}'.")
    job = load_job(pred)
    text, fmt = structure_text(job)
    ctx = read_json(Path(row["job_dir"]) / "run_context.json", default=None)
    html = render_result_card(summary_dict(job), text, ctx=ctx, runtime=st.get("runtime_sec"), next_hint=False,
                              structure_format=fmt)
    return job_name, html


class Stop(Exception):
    """A problem the user can fix: shown in the notebook as one red line, not a traceback."""

    def _render_traceback_(self):
        return ["\x1b[1;31m[✘] " + str(self) + "\x1b[0m"]


UPLOAD_CATEGORIES = {".csv": "tables", ".fa": "tables", ".fasta": "tables", ".faa": "tables", ".fas": "tables",
                     ".pdb": "templates", ".cif": "templates", ".mmcif": "templates", ".a3m": "msas",
                     ".yaml": "yamls", ".yml": "yamls"}


def upload_category(name: str) -> str:
    """Folder for an uploaded file: job tables and FASTA, templates, MSAs, YAML jobs; anything else (a ZIP) goes to uploads/."""
    return UPLOAD_CATEGORIES.get(Path(name).suffix.lower(), "uploads")


# ----------------------------------------------------------------- progress on Google Drive
# A Colab runtime is wiped when it disconnects (about 90 minutes without activity, 12 hours at most on the free plan). With Drive
# progress switched on, every finished job is copied to Drive; in a new runtime the same steps bring the finished jobs back, and
# Step 4 only runs what is left.
DRIVE_SYNC_SUBDIRS = ("manifests", "summaries", "uploads", "inputs", "msa_cache")
DRIVE_SKIP = ("processed", "lightning_logs", "__pycache__")        # Boltz's preprocessing and training logs: large, and not results
DRIVE_STATE_FILES = ("workspace_state.json", "run_context.json", "run_params_batch.json")


def drive_root() -> Path:
    return Path(os.environ.get("BOLTZ2NB_DRIVE_ROOT", "/content/drive/MyDrive"))


def mount_drive() -> Path:
    """MyDrive as a folder, mounting Google Drive first when it is not mounted yet (Colab asks the user for access)."""
    root = drive_root()
    if not root.is_dir():
        try:
            from google.colab import drive
        except ImportError:
            raise SpecError("Google Drive can only be used in Google Colab.") from None
        drive.mount(str(root.parent))
    if not root.is_dir():
        raise SpecError("Google Drive was not mounted. Run this step again and allow access to your Drive.")
    return root


def drive_dir() -> Path | None:
    """The Drive folder this workspace saves to, or None when Drive progress is off."""
    d = load_state().get("drive_dir")
    return Path(d) if d and Path(d).is_dir() else None


def enable_drive_sync(folder: str = "Boltz2_Batch") -> Path:
    """Switch Drive progress on: MyDrive/<folder>/workspace holds the finished jobs. One folder per project."""
    name = re.sub(r"[^\w.\- ]+", "_", str(folder or "").strip()).strip(" .") or "Boltz2_Batch"
    dest = mount_drive() / name / "workspace"
    dest.mkdir(parents=True, exist_ok=True)
    save_state(drive_dir=str(dest), work_root=str(WORK_ROOT))
    return dest


def _copy_tree(src: Path, dst: Path, skip: tuple[str, ...] = DRIVE_SKIP) -> None:
    shutil.copytree(src, dst, dirs_exist_ok=True, copy_function=shutil.copy, ignore=shutil.ignore_patterns(*skip))


def _copy_job(src: Path, dst: Path) -> None:
    """status.json goes last: a job whose copy was cut short has no status file on Drive and is not taken for finished."""
    _copy_tree(src, dst, DRIVE_SKIP + ("status.json",))
    if (src / "status.json").is_file():
        shutil.copy(src / "status.json", dst / "status.json")


def _copy_state(dest: Path) -> None:
    for name in DRIVE_STATE_FILES:
        if (WORK_ROOT / name).is_file():
            shutil.copy(WORK_ROOT / name, dest / name)


def sync_to_drive(job_name: str | None = None, manifest_path: str | None = None) -> str:
    """Copy progress to Drive: one job (``job_name``) with the job list, or everything that is missing there. Returns '' or the problem."""
    dest = drive_dir()
    if dest is None:
        return "Drive progress is not switched on."
    try:
        (dest / "jobs").mkdir(parents=True, exist_ok=True)
        save_state(work_root=str(WORK_ROOT))
        jobs = [WORK_ROOT / "jobs" / f"job_{slugify(job_name)}"] if job_name else sorted((WORK_ROOT / "jobs").glob("job_*"))
        for src in jobs:
            if not src.is_dir():
                continue
            target = dest / "jobs" / src.name
            if job_name or not (target / "status.json").is_file() or \
                    (read_json(src / "status.json", default={}) or {}).get("status") != (read_json(target / "status.json", default={}) or {}).get("status"):
                _copy_job(src, target)
        subdirs = ("manifests", "msa_cache") if job_name else DRIVE_SYNC_SUBDIRS
        for sub_dir in subdirs:
            if (WORK_ROOT / sub_dir).is_dir():
                _copy_tree(WORK_ROOT / sub_dir, dest / sub_dir)
        _copy_state(dest)
    except OSError as e:
        return f"{type(e).__name__}: {e}"
    return ""


def _copy_missing(src: Path, dst: Path) -> int:
    n = 0
    for f in src.rglob("*"):
        target = dst / f.relative_to(src)
        if f.is_file() and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(f, target)
            n += 1
    return n


def _rebase_paths(old_root: str, new_root: str) -> None:
    """Restored files name the workspace of the earlier runtime; point them at this one."""
    files = list((WORK_ROOT / "manifests").glob("*.csv")) + list((WORK_ROOT / "jobs").glob("job_*/status.json")) + \
        list((WORK_ROOT / "jobs").glob("job_*/*.y*ml")) + [WORK_ROOT / "workspace_state.json"]
    for f in files:
        if f.is_file():
            text = f.read_text()
            if old_root in text:
                f.write_text(text.replace(old_root, new_root))


def restore_from_drive() -> dict[str, Any]:
    """Bring back what an earlier runtime saved (Drive progress must be on): finished jobs, the job list, uploads, the MSA cache."""
    dest = drive_dir()
    if dest is None:
        raise SpecError("Drive progress is not switched on.")
    ensure_workspace()
    saved = read_json(dest / "workspace_state.json", default={}) or {}
    restored, finished = 0, 0
    for src in sorted((dest / "jobs").glob("job_*")) if (dest / "jobs").is_dir() else []:
        remote = read_json(src / "status.json", default={}) or {}
        if remote.get("status") != "COMPLETED":
            for yaml_file in src.glob("*.y*ml"):         # the job still has to run: its input file is needed (the job list points at it)
                target = WORK_ROOT / "jobs" / src.name / yaml_file.name
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy(yaml_file, target)
            continue
        finished += 1
        local = WORK_ROOT / "jobs" / src.name
        if (read_json(local / "status.json", default={}) or {}).get("status") != "COMPLETED":
            _copy_job(src, local)
            restored += 1
    for sub_dir in DRIVE_SYNC_SUBDIRS:
        if (dest / sub_dir).is_dir():
            _copy_missing(dest / sub_dir, WORK_ROOT / sub_dir)
    local_state = load_state()
    for key, value in saved.items():
        if key not in local_state and key != "drive_dir":
            local_state[key] = value
    for name in ("run_context.json", "run_params_batch.json"):
        if (dest / name).is_file() and not (WORK_ROOT / name).exists():
            shutil.copy(dest / name, WORK_ROOT / name)
    write_json(_state_path(), local_state)
    old_root = str(saved.get("work_root") or "")
    if old_root and old_root != str(WORK_ROOT):
        _rebase_paths(old_root, str(WORK_ROOT))
    for status_file in (WORK_ROOT / "jobs").glob("job_*/status.json"):      # the runtime died during these: they run again
        st = read_json(status_file, default={}) or {}
        if st.get("status") == "RUNNING":
            st["status"] = "PENDING"
            write_json(status_file, st)
    manifest = load_state().get("manifest")
    return {"folder": str(dest), "finished_on_drive": finished, "restored": restored,
            "manifest": str(manifest) if manifest and Path(manifest).is_file() else ""}
