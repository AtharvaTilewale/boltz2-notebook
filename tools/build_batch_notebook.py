"""Rebuild batch/Boltz2_Batch_v1_beta.ipynb: same engine, a simpler 8-step notebook.

The GPU checks and the shared credits cell are copied from the current file so they stay identical to the other notebooks.
"""
import json
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
PATH = ROOT / "batch" / "Boltz2_Batch_v1_beta.ipynb"
old = json.loads(PATH.read_text(encoding="utf-8"))
code = ["".join(c["source"]) for c in old["cells"] if c["cell_type"] == "code"]
CHECK = "# A GPU runtime is required. This is checked first; without a GPU the cell stops here and nothing below runs.\n"


def gate(src: str, first: bool) -> str:
    """The GPU-check block of an existing cell (from CHECK to the end of its raise)."""
    start = src.index(CHECK)
    end_marker = 'print("[✔] GPU:", _gpus[0] if _gpus else "assumed (test runtime)")\n' if first else \
        '"T4 GPU (or better) > Save, then run the notebook again from the first cell.")\n'
    end = src.index(end_marker) + len(end_marker)
    return src[start:end]


GATE_FIRST = gate(code[0], True)
GATE_LATER = gate(code[1], False)
CREDITS = old["cells"][-1]
assert CREDITS["cell_type"] == "markdown" and "How to cite" in "".join(CREDITS["source"])

INTRO = """# Boltz2-Notebook · Batch

Predict **many structures in one go** with [Boltz-2](https://github.com/jwohlwend/boltz): list your jobs in one file, run them all, then rank and inspect the results. Each job can be a protein, a complex, or a protein with a small molecule (with binding affinity).

> **Experimental.** For a single prediction, the [main notebook](https://colab.research.google.com/github/AtharvaTilewale/boltz2-notebook/blob/main/Boltz2.ipynb) has a guided form and a full report.

### Quick start
1. **Runtime → Change runtime type → T4 GPU** (or better) → **Save**.
2. Run **Step 1** (setup, about 2 minutes).
3. Run **Step 2** and upload your job file, or pick `example` to try three small jobs.
4. Run **Step 3** to choose the settings and check the jobs, then **Step 4** to run them.
5. **Step 5** ranks the results, **Step 6** shows one job in 3-D, **Step 7** explains failures, **Step 8** downloads everything.

### Your job file
A **CSV table**, one row per job, is the most flexible. Only `job_name` and `protein_sequence` are required:

```csv
job_name,protein_sequence,ligand_smiles,binder
apo_kinase,MKTAYIAKQRQISFVKSHFSRQLEERLGL,,
kinase_aspirin,MKTAYIAKQRQISFVKSHFSRQLEERLGL,CC(=O)Oc1ccccc1C(=O)O,B
dimer,MKTAYIAKQRQISF:MKTAYIAKQRQISF,,
```

- Separate the chains of a complex with `:`.
- A ligand is given as `ligand_smiles` or `ligand_ccd` (a PDB code such as `ATP`). Give it a chain letter in `binder` to also predict its binding affinity.
- Optional columns: `dna_sequence`, `rna_sequence`, `msa_mode` (`server` or `none`), `msa_path`, `template_file`, `template_chain_id`, `affinity` (`true`/`false`), `cyclic` (`true`, or the chain letters, for cyclic peptides), `seed`, `notes`.
- Also accepted: a **FASTA** file (proteins only; the header is the job name) or a **ZIP of Boltz YAML files**.

Full column reference and worked examples: [batch guide](https://github.com/AtharvaTilewale/boltz2-notebook/blob/main/batch/README.md).

> **Reading the ranking.** Boltz-2's affinity ranks molecules *against one target*. Use the binding probability to tell likely binders from non-binders and the IC50 only to order related compounds; scores of different targets are not comparable. A run varies with its random seed, so Step 2 can repeat every job with different seeds and Step 5 shows the spread. Colab disconnects: tick **KEEP_PROGRESS_ON_DRIVE** in Step 1 to keep finished jobs. Screening one target against many molecules? The [ligand-screening notebook](https://colab.research.google.com/github/AtharvaTilewale/boltz2-notebook/blob/main/screen/Boltz2_Ligand_Screen.ipynb) does it with fewer choices.
"""

SETUP = f"""# @title 1. Set up Boltz-2
# @markdown Installs Boltz-2 and prepares the batch workspace (about 2 minutes, once per session; running it again is safe).
{GATE_FIRST}
NOTEBOOK_VERSION = "main"  # @param {{type:"string"}}
KEEP_PROGRESS_ON_DRIVE = False  # @param {{type:"boolean"}}
DRIVE_FOLDER = "Boltz2_Batch"  # @param {{type:"string"}}
# @markdown - **NOTEBOOK_VERSION**: git tag or branch of boltz2-notebook to use (`main` = latest development code).
# @markdown - **KEEP_PROGRESS_ON_DRIVE**: copies every finished job to `MyDrive/DRIVE_FOLDER`. After a disconnect, run Steps 1 and 2 again (with the same settings) and Step 4 continues where it stopped. Asks for Drive access.

import os, shutil, subprocess, sys
os.chdir("/content")
REPO = "/content/boltz2-notebook"
os.environ.update({{
    "FORCE_REINSTALL": "0",
    "BOLTZ2NB_SEND_USAGE_STATS": "0",          # the batch notebook sends no usage reports
    "BOLTZ2NB_REPO_DIR": REPO,
    "BOLTZ2NB_BASE_DIR": "/content/boltz_data",
    "BOLTZ2NB_BATCH_ROOT": "/content/boltz_batch",
}})

def _clone(ref):
    return subprocess.run(["git", "clone", "--quiet", "--depth", "1", "--branch", ref,
                           "https://github.com/AtharvaTilewale/boltz2-notebook.git", REPO],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0

if not os.path.exists(REPO):
    if _clone(NOTEBOOK_VERSION):
        print(f"[✔] Notebook code {{NOTEBOOK_VERSION}} fetched.")
    else:
        print(f"[!] '{{NOTEBOOK_VERSION}}' is not a tag/branch of the repository; using 'main'.")
        if not _clone("main"):
            raise SystemExit("Could not download boltz2-notebook. Check the internet connection of the runtime.")
elif os.path.isdir(REPO + "/.git"):      # a runtime that already has a copy (an earlier version, or an earlier run of this cell): move it to the chosen version
    _git = lambda *a: subprocess.run(["git", "-C", REPO, *a], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    if _git("fetch", "--quiet", "--depth", "1", "origin", NOTEBOOK_VERSION) and _git("checkout", "--quiet", "--force", "FETCH_HEAD"):
        print(f"[✔] Notebook code {{NOTEBOOK_VERSION}} ready.")
    else:
        print(f"[!] Could not switch the copy of the code already in this runtime to '{{NOTEBOOK_VERSION}}'; using it as it is.")

%run /content/boltz2-notebook/scripts/v2/setup.py

from boltz2nb import batch as B
B.set_work_root("/content/boltz_batch")
B.ensure_workspace()
for _sub in ("inputs/tables", "inputs/yamls", "inputs/templates", "inputs/msas"):
    os.makedirs(f"/content/boltz_batch/{{_sub}}", exist_ok=True)
B.save_state(notebook_version=NOTEBOOK_VERSION, drive_dir="")
print("[✔] Batch workspace ready: /content/boltz_batch")
if KEEP_PROGRESS_ON_DRIVE:
    try:
        _dest = B.enable_drive_sync(DRIVE_FOLDER)
        _back = B.restore_from_drive()
    except (B.SpecError, OSError) as e:
        raise B.Stop(str(e)) from None
    print(f"[✔] Progress is saved to Google Drive: {{_dest}}")
    if _back["finished_on_drive"]:
        print(f"[✔] {{_back['finished_on_drive']}} finished job(s) found on Drive ({{_back['restored']}} brought back into this runtime). "
              "Run Step 2 with INPUT = resume (or load the same file again), then Step 4.")
"""

INPUTS = f"""# @title 2. Add your jobs
# @markdown Give the file that lists your jobs: a **CSV** table, a **FASTA** file or a **ZIP of YAML files**.
{GATE_LATER}
INPUT = "upload"  # @param ["upload", "example", "path", "resume"]
INPUT_PATH = ""  # @param {{type:"string"}}
REPLICATES = 1  # @param [1, 2, 3, 5] {{type:"raw"}}
# @markdown - **upload**: a file picker opens below. Template (`.pdb`/`.cif`) and MSA (`.a3m`) files named in your CSV can be selected together with it.
# @markdown - **example**: three small jobs (a protein, the same protein with aspirin, a dimer) to try the notebook.
# @markdown - **path**: a file or folder already in this runtime or in Google Drive, e.g. `/content/drive/MyDrive/jobs.csv`. A bare file name is looked up in the notebook folders.
# @markdown - **resume**: continue the job list of an earlier session (needs KEEP_PROGRESS_ON_DRIVE in Step 1).
# @markdown - **REPLICATES**: run every job this many times with different random seeds (1 = once). Step 5 then shows the spread between the runs, which tells you how much of the ranking is noise. Costs that many times the GPU time.

import os
from pathlib import Path
from IPython.display import display
from boltz2nb import batch as B
B.set_work_root("/content/boltz_batch")

try:
    if INPUT == "upload":
        from google.colab import files
        _uploaded = files.upload()
        if not _uploaded:
            raise B.SpecError("Nothing was uploaded. Run the cell again and choose your file.")
        _saved = [B.save_uploaded_file(name, data, category=B.upload_category(name)) for name, data in _uploaded.items()]
        job_file = B.pick_job_file(_saved)
        _extra = [Path(p).name for p in _saved if p != job_file]
        if _extra:
            print("[i] Also uploaded:", ", ".join(_extra))
    elif INPUT == "example":
        job_file = str(B.make_example_csv())
    elif INPUT == "resume":
        manifest = B.current_manifest()
        job_file = B.load_state().get("input_file") or manifest
    else:
        if str(INPUT_PATH).startswith("/content/drive") and not os.path.isdir("/content/drive/MyDrive"):
            from google.colab import drive
            drive.mount("/content/drive")
        job_file = str(B.find_input(INPUT_PATH))
    if INPUT != "resume":
        manifest = B.build_manifest_auto(job_file, manifest_name=Path(job_file).stem or "batch", replicates=int(REPLICATES))
except (B.SpecError, ValueError, OSError) as e:
    raise B.Stop(str(e)) from None

B.save_state(manifest=str(manifest), input_file=str(job_file))
check = B.validate_manifest(str(manifest))
bad = check[~check["valid"]]
print(f"[✔] {{len(check)}} job(s) read from {{Path(job_file).name}}" + (f" ({{int(REPLICATES)}} runs of each)" if int(REPLICATES) > 1 and INPUT != "resume" else "") + ".")
_done = B.manifest_overview(str(manifest)).get("COMPLETED", 0)
if _done:
    print(f"[✔] {{_done}} of them already finished (kept; Step 4 skips them).")
if len(bad):
    print(f"[!] {{len(bad)}} job(s) have problems and will be skipped unless you fix the file and run this step again:")
    display(bad[["job_name", "problems"]].reset_index(drop=True))
display(check[["job_name", "valid"]].head(25))
if len(check) > 25:
    print(f"... and {{len(check) - 25}} more")
"""

SETTINGS = f"""# @title 3. Choose settings and check the jobs
{GATE_LATER}
RUN_PROFILE = "balanced"  # @param ["fast", "balanced", "scientific", "custom"]
# @markdown - **fast**: quick checks (2 recycling steps, 50 sampling steps, shallow MSA).
# @markdown - **balanced**: the usual choice (3 recycling steps, 200 sampling steps, 1 sample).
# @markdown - **scientific**: best quality, slowest (5 recycling steps, 5 samples, physical potentials).
# @markdown - **custom**: use the four values below.
# @markdown ---
# @markdown **Custom settings** (only used when RUN_PROFILE is `custom`)
RECYCLING_STEPS = 3  # @param {{type:"integer"}}
SAMPLING_STEPS = 200  # @param {{type:"integer"}}
DIFFUSION_SAMPLES = 1  # @param {{type:"integer"}}
USE_POTENTIALS = False  # @param {{type:"boolean"}}
# @markdown ---
OUTPUT_FORMAT = "pdb"  # @param ["pdb", "mmcif"]
# @markdown - **OUTPUT_FORMAT**: `pdb` opens everywhere; `mmcif` is needed for very large complexes.
# @markdown ---
# @markdown **Advanced** (leave as they are unless you know you need them)
METHOD = "Boltz default"  # @param ["Boltz default", "x-ray diffraction", "electron microscopy", "solution nmr", "md", "solid-state nmr", "theoretical model", "other"]
AFFINITY_MW_CORRECTION = False  # @param {{type:"boolean"}}
# @markdown - **METHOD**: the kind of experiment the structure should resemble.
# @markdown - **AFFINITY_MW_CORRECTION**: Boltz's optional molecular-weight term for the affinity value.

from IPython.display import display
from boltz2nb import batch as B
B.set_work_root("/content/boltz_batch")

try:
    manifest = B.current_manifest()
    params = B.batch_run_params(RUN_PROFILE, output_format=OUTPUT_FORMAT, method=None if METHOD == "Boltz default" else METHOD,
                                affinity_mw_correction=bool(AFFINITY_MW_CORRECTION), custom={{
        "recycling_steps": int(RECYCLING_STEPS), "sampling_steps": int(SAMPLING_STEPS),
        "diffusion_samples": int(DIFFUSION_SAMPLES), "use_potentials": bool(USE_POTENTIALS)}})
except (B.SpecError, ValueError) as e:
    raise B.Stop(str(e)) from None
B.save_run_params(params)
print(f"[✔] Settings ({{RUN_PROFILE}}): {{params['recycling_steps']}} recycling steps, {{params['sampling_steps']}} sampling steps, "
      f"{{params['diffusion_samples']}} sample(s), potentials {{'on' if params['use_potentials'] else 'off'}}, "
      f"MSA depth {{params['max_msa_seqs']}}, output {{params['output_format']}}.")

pre = B.preflight_manifest(manifest, params)
ready = int(pre["ready_to_run"].sum())
print(f"[✔] {{ready}} of {{len(pre)}} job(s) ready to run.")
issues = pre[(pre["issue_count"] > 0) | (pre["warning_count"] > 0)]
if len(issues):
    cols = [c for c in ("job_name", "ready_to_run", "issues", "warnings") if c in issues.columns]
    print("[!] Check these before running:")
    display(issues[cols].reset_index(drop=True))
"""

RUN = f"""# @title 4. Run the jobs
# @markdown Runs the jobs one after another. Completed jobs are skipped, so you can stop the cell and run it again to continue.
{GATE_LATER}
MAX_JOBS = 0  # @param {{type:"integer"}}
RETRY_FAILED = False  # @param {{type:"boolean"}}
RERUN_COMPLETED = False  # @param {{type:"boolean"}}
# @markdown - **MAX_JOBS**: stop after this many jobs (0 = all).
# @markdown - **RETRY_FAILED**: run failed jobs again (after fixing their cause).
# @markdown - **RERUN_COMPLETED**: run finished jobs again too, for example after changing the settings in Step 3.

from IPython.display import display
from boltz2nb import batch as B
B.set_work_root("/content/boltz_batch")

try:
    manifest = B.current_manifest()
    params = dict(B.load_run_params(), skip_completed=not RERUN_COMPLETED, retry_failed=bool(RETRY_FAILED))
except B.SpecError as e:
    raise B.Stop(str(e)) from None
B.run_manifest(manifest, run_params=params, max_jobs=int(MAX_JOBS) if int(MAX_JOBS) > 0 else None, verbose=True)
overview = B.manifest_overview(manifest)
print(f"\\n[✔] Done: {{overview.get('COMPLETED', 0)}} completed, {{overview.get('FAILED', 0)}} failed, "
      f"{{overview.get('PENDING', 0)}} not run yet (of {{overview['jobs']}}).")
if overview.get("FAILED"):
    print("[i] Step 7 explains what went wrong with the failed jobs.")
"""

RESULTS = f"""# @title 5. Rank the results
{GATE_LATER}
RANK_BY = "auto"  # @param ["auto", "affinity_probability_binary", "affinity_pred_value", "confidence_score", "iptm", "complex_plddt", "ptm", "min_interface_pae"]
TOP_N = 20  # @param {{type:"integer"}}
# @markdown - **auto**: binding probability when jobs have a ligand, else interface ipTM, else confidence.
# @markdown - `affinity_pred_value` is log10 IC50 in µM (lower binds tighter); `min_interface_pae` is in Å (lower is better). For the others, higher is better.

from IPython.display import display
from boltz2nb import batch as B
B.set_work_root("/content/boltz_batch")

try:
    manifest = B.current_manifest()
    summary = B.summarize_manifest(manifest)
    ranked = B.rank_results(summary, top_n=int(TOP_N), metric=RANK_BY)
except (B.SpecError, ValueError) as e:
    raise B.Stop(str(e)) from None
if ranked.empty:
    print("[!] No completed job to rank yet. Run Step 4 first.")
else:
    metric = RANK_BY if RANK_BY != "auto" else summary["rank_metric"].iloc[0]
    print(f"[✔] Top {{len(ranked)}} job(s) by {{metric}}:")
    cols = ["job_name", metric] + [c for c in ("n_runs", "spread", "percentile_in_target", "confidence_score", "iptm", "complex_plddt",
                                               "affinity_probability_binary", "ic50_um", "min_interface_pae", "runtime_sec") if c != metric]
    display(ranked[[c for c in cols if c in ranked.columns and (c != "n_runs" or (ranked["n_runs"] > 1).any())
                    and (c not in ("percentile_in_target", "spread") or ranked[c].notna().any())]].round(3))
    for _note in B.ranking_notes(ranked, metric):
        print("[i]", _note)
print("[i] Full table for all jobs: /content/boltz_batch/summaries/batch_results_summary.csv")
"""

VIEW = f"""# @title 6. Look at one job
{GATE_LATER}
JOB_NAME = ""  # @param {{type:"string"}}
# @markdown - **JOB_NAME**: leave empty to see the best-ranked job, or type a job name from Step 5.

from IPython.display import HTML, display
from boltz2nb import batch as B
B.set_work_root("/content/boltz_batch")

try:
    manifest = B.current_manifest()
    shown, card = B.job_result_html(manifest, str(JOB_NAME).strip())
except B.SpecError as e:
    raise B.Stop(str(e)) from None
display(HTML(card))
_done = B.summarize_manifest(manifest).query("status == 'COMPLETED'")["job_name"].tolist()
_others = [j for j in _done if j != shown]
if _others:
    print("Other completed jobs:", ", ".join(_others[:30]) + (" ..." if len(_others) > 30 else ""))
"""

FAILED = f"""# @title 7. Why did a job fail?
{GATE_LATER}
JOB_NAME = ""  # @param {{type:"string"}}
# @markdown - Leave **JOB_NAME** empty for the list of failed jobs with their likely cause; type a name to see the end of its log.

from IPython.display import display
from boltz2nb import batch as B
B.set_work_root("/content/boltz_batch")

try:
    manifest = B.current_manifest()
    diag = B.failure_diagnostics_table(manifest)
    if str(JOB_NAME).strip():
        print(f"--- last lines of the log of {{JOB_NAME}} ---")
        print(B.log_tail(manifest, str(JOB_NAME).strip()))
    elif diag.empty:
        print("[✔] No failed jobs.")
    else:
        print(f"[!] {{len(diag)}} failed job(s):")
        display(diag[["job_name", "likely_cause", "suggested_fix"]])
        print("[i] Type a JOB_NAME above to see the end of its log. Fix the cause, then run Step 4 with RETRY_FAILED ticked.")
except B.SpecError as e:
    raise B.Stop(str(e)) from None
"""

EXPORT = f"""# @title 8. Download or save the results
# @markdown Packs the job list, every job's structures, scores and logs, and the summary tables into one ZIP.
{GATE_LATER}
EXPORT_NAME = "boltz2_batch"  # @param {{type:"string"}}
DOWNLOAD_ZIP = True  # @param {{type:"boolean"}}
SAVE_TO_DRIVE = False  # @param {{type:"boolean"}}
# @markdown - **SAVE_TO_DRIVE**: also copy the ZIP to `MyDrive/boltz_batch/exports` (asks for Drive access the first time).

import os, shutil
from pathlib import Path
from boltz2nb import batch as B
B.set_work_root("/content/boltz_batch")

try:
    manifest = B.current_manifest()
except B.SpecError as e:
    raise B.Stop(str(e)) from None
zip_path = B.create_export_zip(manifest, export_name=str(EXPORT_NAME).strip() or "boltz2_batch")
print(f"[✔] ZIP created: {{zip_path}} ({{zip_path.stat().st_size / 1e6:.1f}} MB)")
if SAVE_TO_DRIVE:
    from google.colab import drive
    if not os.path.isdir("/content/drive/MyDrive"):
        drive.mount("/content/drive")
    dest = Path("/content/drive/MyDrive/boltz_batch/exports")
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(zip_path, dest / zip_path.name)
    print(f"[✔] Copied to Google Drive: {{dest / zip_path.name}}")
if DOWNLOAD_ZIP:
    from google.colab import files
    files.download(str(zip_path))
"""


def md(text):
    return {"cell_type": "markdown", "metadata": {}, "source": text.splitlines(keepends=True)}


def cc(text):
    return {"cell_type": "code", "execution_count": None, "metadata": {"cellView": "form"}, "outputs": [],
            "source": text.splitlines(keepends=True)}


nb = {
    "cells": [md(INTRO), cc(SETUP), cc(INPUTS), cc(SETTINGS), cc(RUN), cc(RESULTS), cc(VIEW), cc(FAILED), cc(EXPORT), CREDITS],
    "metadata": {"colab": {"name": "Boltz2_Batch.ipynb", "provenance": []},
                 "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                 "language_info": {"name": "python"}},
    "nbformat": old.get("nbformat", 4), "nbformat_minor": old.get("nbformat_minor", 5),
}
PATH.write_text(json.dumps(nb, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
print("written", PATH, len(nb["cells"]), "cells")
