"""Build screen/Boltz2_Ligand_Screen.ipynb. The GPU checks and the credits cell are copied from the (rebuilt) batch notebook."""
import json
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
batch = json.loads((ROOT / "batch" / "Boltz2_Batch_v1_beta.ipynb").read_text(encoding="utf-8"))
code = ["".join(c["source"]) for c in batch["cells"] if c["cell_type"] == "code"]
CHECK = "# A GPU runtime is required. This is checked first; without a GPU the cell stops here and nothing below runs.\n"


def gate(src, first):
    start = src.index(CHECK)
    end_marker = 'print("[✔] GPU:", _gpus[0] if _gpus else "assumed (test runtime)")\n' if first else \
        '"T4 GPU (or better) > Save, then run the notebook again from the first cell.")\n'
    return src[start:src.index(end_marker) + len(end_marker)]


GATE_FIRST, GATE_LATER = gate(code[0], True), gate(code[1], False)
CREDITS = batch["cells"][-1]
assert CREDITS["cell_type"] == "markdown" and "How to cite" in "".join(CREDITS["source"])
ROOT_DIR = "/content/boltz_screen"

INTRO = """# Boltz2-Notebook · Ligand screening

Rank a list of **small molecules against one protein** with [Boltz-2](https://github.com/jwohlwend/boltz). You give the target sequence and the molecules; the notebook predicts each complex with its binding affinity, then shows a ranked table with a drawing of every molecule.

> **Experimental.** For one molecule, the [main notebook](https://colab.research.google.com/github/AtharvaTilewale/boltz2-notebook/blob/main/Boltz2.ipynb) gives a full report. For many different jobs (several targets, DNA/RNA, templates), use the [batch notebook](https://colab.research.google.com/github/AtharvaTilewale/boltz2-notebook/blob/main/batch/Boltz2_Batch_v1_beta.ipynb).

### Quick start
1. **Runtime → Change runtime type → T4 GPU** (or better) → **Save**.
2. Run **Step 1** (setup, about 2 minutes). Tick *KEEP_PROGRESS_ON_DRIVE* if the screen will take hours: finished molecules are then saved to your Drive and survive a disconnect.
3. **Step 2**: the protein target. Tick *USE_EXAMPLE* to try human carbonic anhydrase II with six molecules and a known binder as the control.
4. **Step 3**: your molecules, as a file (a table with a `smiles` column, or one `SMILES name` per line) or typed in.
5. **Step 4**: choose the quality and check the job list, then **Step 5** to run. Try 2 or 3 molecules first (*MAX_JOBS*) to see how long one takes on your GPU.
6. **Step 6** ranks the molecules, **Step 7** shows one in 3-D, **Step 8** downloads everything.

### What this can and cannot tell you
- The **binding probability** separates likely binders from non-binders; the **IC50** is only good for ordering related molecules. Neither is a measurement, and values of different targets cannot be compared.
- Add a **known binder as a control** (Step 4). If it does not rank near the top, trust the order of the others less.
- One run is one draw: predictions change with the random seed. *REPLICATES* in Step 4 repeats each molecule with other seeds and shows the spread; molecules closer than that spread are tied.
- Boltz-2 was trained on affinity data of molecules up to **56 heavy atoms**; larger ones get a warning and anything above **128** is not run. Metal ions, cofactors and structural waters in the pocket are not modelled well, and DNA/RNA targets are not covered.
- Treat the top of the list as candidates to test, not as results.
"""

SETUP = """# @title 1. Set up Boltz-2
# @markdown Installs Boltz-2 and prepares the screening workspace (about 2 minutes, once per session; running it again is safe).
@@GATE_FIRST@@
NOTEBOOK_VERSION = "main"  # @param {type:"string"}
KEEP_PROGRESS_ON_DRIVE = False  # @param {type:"boolean"}
DRIVE_FOLDER = "Boltz2_Screen"  # @param {type:"string"}
# @markdown - **NOTEBOOK_VERSION**: git tag or branch of boltz2-notebook to use (`main` = latest development code).
# @markdown - **KEEP_PROGRESS_ON_DRIVE**: copies every finished molecule to `MyDrive/DRIVE_FOLDER`. After a disconnect, run Steps 1 to 4 again with the same input and Step 5 continues where it stopped. Asks for Drive access.

import os, shutil, subprocess, sys
os.chdir("/content")
REPO = "/content/boltz2-notebook"
os.environ.update({
    "FORCE_REINSTALL": "0",
    "BOLTZ2NB_SEND_USAGE_STATS": "0",          # this notebook sends no usage reports
    "BOLTZ2NB_REPO_DIR": REPO,
    "BOLTZ2NB_BASE_DIR": "/content/boltz_data",
    "BOLTZ2NB_BATCH_ROOT": "@@ROOT@@",
})

def _clone(ref):
    return subprocess.run(["git", "clone", "--quiet", "--depth", "1", "--branch", ref,
                           "https://github.com/AtharvaTilewale/boltz2-notebook.git", REPO],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0

if not os.path.exists(REPO):
    if _clone(NOTEBOOK_VERSION):
        print(f"[✔] Notebook code {NOTEBOOK_VERSION} fetched.")
    else:
        print(f"[!] '{NOTEBOOK_VERSION}' is not a tag/branch of the repository; using 'main'.")
        if not _clone("main"):
            raise SystemExit("Could not download boltz2-notebook. Check the internet connection of the runtime.")
elif os.path.isdir(REPO + "/.git"):      # a runtime that already has a copy (an earlier version, or an earlier run of this cell): move it to the chosen version
    _git = lambda *a: subprocess.run(["git", "-C", REPO, *a], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    if _git("fetch", "--quiet", "--depth", "1", "origin", NOTEBOOK_VERSION) and _git("checkout", "--quiet", "--force", "FETCH_HEAD"):
        print(f"[✔] Notebook code {NOTEBOOK_VERSION} ready.")
    else:
        print(f"[!] Could not switch the copy of the code already in this runtime to '{NOTEBOOK_VERSION}'; using it as it is.")

%run /content/boltz2-notebook/scripts/v2/setup.py

from boltz2nb import batch as B
B.set_work_root("@@ROOT@@")
B.ensure_workspace()
B.save_state(notebook_version=NOTEBOOK_VERSION, drive_dir="")
print("[✔] Screening workspace ready: @@ROOT@@")
if KEEP_PROGRESS_ON_DRIVE:
    try:
        _dest = B.enable_drive_sync(DRIVE_FOLDER)
        _back = B.restore_from_drive()
    except (B.SpecError, OSError) as e:
        raise B.Stop(str(e)) from None
    print(f"[✔] Progress is saved to Google Drive: {_dest}")
    if _back["finished_on_drive"]:
        print(f"[✔] {_back['finished_on_drive']} finished molecule(s) found on Drive ({_back['restored']} brought back into this runtime). "
              "Run Steps 2 to 4 with the same input, then Step 5 runs only what is left.")
"""

TARGET = """# @title 2. The protein target
# @markdown The protein the molecules are tested against: its amino-acid sequence, one letter per residue.
@@GATE_LATER@@
TARGET_NAME = "my_target"  # @param {type:"string"}
TARGET_SEQUENCE = ""  # @param {type:"string"}
USE_EXAMPLE = False  # @param {type:"boolean"}
# @markdown - **TARGET_SEQUENCE**: paste the sequence (a FASTA record also works). For a complex, join the chains with `:`. Without a pocket in the structure the molecules cannot be ranked, so give the domain that binds, not a whole large protein.
# @markdown - **USE_EXAMPLE**: human carbonic anhydrase II (UniProt P00918, 260 residues), whose known inhibitors are sulfonamides.

from boltz2nb import batch as B
from boltz2nb import screen as S
B.set_work_root("@@ROOT@@")

if USE_EXAMPLE:
    TARGET_NAME, TARGET_SEQUENCE = S.EXAMPLE_TARGET_NAME, S.EXAMPLE_TARGET
info = S.check_target(TARGET_SEQUENCE)
if info["problems"]:
    raise B.Stop(" ".join(info["problems"]))
B.save_state(screen_target_name=B.slugify(TARGET_NAME), screen_chains=info["chains"], screen_example=bool(USE_EXAMPLE))
print(f"[✔] Target {B.slugify(TARGET_NAME)}: {len(info['chains'])} chain(s), {info['residues']} residues.")
for w in info["warnings"]:
    print("[!]", w)
"""

COMPOUNDS = """# @title 3. The molecules
# @markdown The molecules to test, as SMILES. One molecule per line of a file, or typed in below.
@@GATE_LATER@@
COMPOUNDS = "upload"  # @param ["upload", "example", "list", "path"]
COMPOUND_LIST = ""  # @param {type:"string"}
COMPOUND_PATH = ""  # @param {type:"string"}
KEEP_LARGEST_FRAGMENT = True  # @param {type:"boolean"}
# @markdown - **upload**: choose a file (.csv, .tsv, .smi or .txt). A table needs a `smiles` column and may have a `name` column; or give one `SMILES name` per line.
# @markdown - **example**: six small molecules to try with the example target (related molecules and unrelated ones); the known binder is added as the control in Step 4.
# @markdown - **list**: type them in COMPOUND_LIST, separated by `;`, for example `aspirin CC(=O)Oc1ccccc1C(=O)O ; caffeine Cn1cnc2c1c(=O)n(C)c(=O)n2C`.
# @markdown - **path**: a file in this runtime or in Google Drive, e.g. `/content/drive/MyDrive/library.csv`.
# @markdown - **KEEP_LARGEST_FRAGMENT**: for a salt such as `[Na+].CC(=O)[O-]`, keep the large part and drop the counter-ion.

import os
from pathlib import Path
from IPython.display import HTML, display
from boltz2nb import batch as B
from boltz2nb import screen as S
B.set_work_root("@@ROOT@@")

try:
    state = B.load_state()
    if not state.get("screen_chains"):
        raise B.SpecError("No target yet. Run Step 2 first.")
    control = None
    if COMPOUNDS == "upload":
        from google.colab import files
        _uploaded = files.upload()
        if not _uploaded:
            raise B.SpecError("Nothing was uploaded. Run the cell again and choose your file.")
        _name, _data = next(iter(_uploaded.items()))
        B.save_uploaded_file(_name, _data, category="tables")
        text = _data.decode("utf-8", errors="replace")
    elif COMPOUNDS == "example":
        text = "\\n".join(f"{n} {s}" for n, s in S.EXAMPLE_COMPOUNDS)
        control = S.EXAMPLE_CONTROL
        if not state.get("screen_example"):
            print("[!] The example molecules are meant for the example target (tick USE_EXAMPLE in Step 2); with another target they only show how the notebook works.")
    elif COMPOUNDS == "list":
        text = "\\n".join(part.strip() for part in str(COMPOUND_LIST).split(";") if part.strip())
    else:
        if str(COMPOUND_PATH).startswith("/content/drive") and not os.path.isdir("/content/drive/MyDrive"):
            from google.colab import drive
            drive.mount("/content/drive")
        text = B.find_input(COMPOUND_PATH).read_text(errors="replace")
    found = S.parse_compounds(text)
    if not found:
        raise B.SpecError("No molecules found. Give a table with a smiles column, or one 'SMILES name' per line.")
    table = S.check_compounds(found, keep_largest_fragment=bool(KEEP_LARGEST_FRAGMENT))
    S.save_checked(table, state.get("screen_target_name", "target"), state["screen_chains"])
    B.save_state(screen_control=list(control) if control else None)
except (B.SpecError, ValueError, OSError) as e:
    raise B.Stop(str(e)) from None

n_ok = int(table["include"].sum())
print(f"[✔] {len(table)} molecule(s) read: {n_ok} will be run, {len(table) - n_ok} will not (marked below).")
display(HTML(S.compounds_html(table)))
if n_ok == 0:
    raise B.Stop("No molecule can be run. Fix the ones marked above and run this step again.")
"""

SETTINGS = """# @title 4. Choose settings and check the job list
@@GATE_LATER@@
RUN_PROFILE = "balanced"  # @param ["fast", "balanced", "scientific"]
# @markdown - **fast**: a quick look (2 recycling steps, 50 sampling steps). Good for testing; the order may change with a better profile.
# @markdown - **balanced**: the usual choice (3 recycling steps, 200 sampling steps).
# @markdown - **scientific**: best quality and slowest (5 recycling steps, 5 samples, physical potentials).
CONTROL_NAME = ""  # @param {type:"string"}
CONTROL_SMILES = ""  # @param {type:"string"}
# @markdown - **CONTROL_NAME / CONTROL_SMILES**: a molecule known to bind this target. It is run with the others and Step 6 says where it ranked. (With the example molecules the known binder is added for you.)
REPLICATES = 1  # @param [1, 2, 3, 5] {type:"raw"}
MAX_COMPOUNDS = 0  # @param {type:"integer"}
# @markdown - **REPLICATES**: run every molecule this many times with different random seeds; Step 6 shows how far the runs differ. Costs that many times the GPU time.
# @markdown - **MAX_COMPOUNDS**: use only the first molecules of the list (0 = all), to test the setup on a few.
AFFINITY_MW_CORRECTION = False  # @param {type:"boolean"}
MSA_MODE = "server"  # @param ["server", "none"]
# @markdown - **AFFINITY_MW_CORRECTION**: Boltz's optional molecular-weight term for the affinity value.
# @markdown - **MSA_MODE**: `server` builds the alignment once for the target (about a minute) and reuses it for every molecule; `none` skips it (faster, less accurate).

from IPython.display import display
from boltz2nb import batch as B
from boltz2nb import screen as S
B.set_work_root("@@ROOT@@")

try:
    name, chains, table = S.load_checked()
    control = B.load_state().get("screen_control")
    if str(CONTROL_SMILES).strip():
        control = [CONTROL_NAME.strip() or "known_binder", CONTROL_SMILES.strip()]
        _d = S.describe_smiles(control[1])
        if _d["valid"] is False:
            raise B.SpecError(f"The control molecule is not valid: {_d['message']}")
    csv_path = S.write_screen_csv(name, chains, table, msa_mode=MSA_MODE, control=tuple(control) if control else None,
                                  max_compounds=int(MAX_COMPOUNDS))
    manifest = B.build_manifest_from_csv(str(csv_path), manifest_name=f"screen_{name}", replicates=int(REPLICATES))
    params = B.batch_run_params(RUN_PROFILE, affinity_mw_correction=bool(AFFINITY_MW_CORRECTION))
except (B.SpecError, ValueError, OSError) as e:
    raise B.Stop(str(e)) from None
B.save_state(manifest=str(manifest), input_file=str(csv_path))
B.save_run_params(params)
print(f"[✔] Settings ({RUN_PROFILE}): {params['recycling_steps']} recycling steps, {params['sampling_steps']} sampling steps, "
      f"{params['diffusion_samples']} sample(s), potentials {'on' if params['use_potentials'] else 'off'}.")

pre = B.preflight_manifest(manifest, params)
ready = int(pre["ready_to_run"].sum())
print(f"[✔] {ready} of {len(pre)} job(s) ready to run" + (" (including the control)." if control else "."))
_finished = B.manifest_overview(str(manifest)).get("COMPLETED", 0)
if _finished:
    print(f"[✔] {_finished} of them are already finished (kept; Step 5 skips them).")
issues = pre[(pre["issue_count"] > 0) | (pre["warning_count"] > 0)]
if len(issues):
    print("[!] Check these before running:")
    display(issues[[c for c in ("job_name", "issues", "warnings") if c in issues.columns]].reset_index(drop=True))
print("[i] Run 2 or 3 jobs first (MAX_JOBS in Step 5) to see how long one takes on this GPU before starting the whole list.")
"""

RUN = """# @title 5. Run the screen
# @markdown Runs the molecules one after another. Finished ones are skipped, so you can stop the cell and run it again to continue.
@@GATE_LATER@@
MAX_JOBS = 0  # @param {type:"integer"}
RETRY_FAILED = False  # @param {type:"boolean"}
RERUN_COMPLETED = False  # @param {type:"boolean"}
# @markdown - **MAX_JOBS**: stop after this many jobs (0 = all). Use 2 or 3 to time one first.
# @markdown - **RETRY_FAILED**: run failed jobs again (after fixing their cause).
# @markdown - **RERUN_COMPLETED**: run finished jobs again too, for example after changing the settings in Step 4.

from boltz2nb import batch as B
from boltz2nb import screen as S
B.set_work_root("@@ROOT@@")

try:
    manifest = B.current_manifest()
    params = dict(B.load_run_params(), skip_completed=not RERUN_COMPLETED, retry_failed=bool(RETRY_FAILED))
except B.SpecError as e:
    raise B.Stop(str(e)) from None
B.run_manifest(manifest, run_params=params, max_jobs=int(MAX_JOBS) if int(MAX_JOBS) > 0 else None, verbose=True)
overview = B.manifest_overview(manifest)
print(f"\\n[✔] {overview.get('COMPLETED', 0)} completed, {overview.get('FAILED', 0)} failed, "
      f"{overview.get('PENDING', 0)} not run yet (of {overview['jobs']}).")
print("[i]", S.timing_text(manifest))
"""

RANK = """# @title 6. Rank the molecules
@@GATE_LATER@@
RANK_BY = "affinity_probability_binary"  # @param ["affinity_probability_binary", "affinity_pred_value", "confidence_score", "iptm"]
TOP_N = 30  # @param {type:"integer"}
# @markdown - **affinity_probability_binary**: the chance the molecule is a binder, best first. **affinity_pred_value** is log10 IC50 in µM (lower is tighter).

from IPython.display import HTML, display
from boltz2nb import batch as B
from boltz2nb import screen as S
B.set_work_root("@@ROOT@@")

try:
    manifest = B.current_manifest()
    ranked, notes = S.screen_results(manifest, RANK_BY)
except (B.SpecError, ValueError) as e:
    raise B.Stop(str(e)) from None
if ranked.empty:
    print("[!] No finished molecule to rank yet. Run Step 5 first.")
else:
    display(HTML(S.screen_table_html(ranked, top_n=int(TOP_N))))
    print(f"[✔] {len(ranked)} molecule(s) ranked by {RANK_BY}.")
    control_line = S.control_summary(ranked)
    if control_line:
        print("[i]", control_line)
    for note in notes:
        print("[i]", note)
    print("[i] Table:", S.save_results_csv(ranked))
_failed = B.failure_diagnostics_table(manifest)
if len(_failed):
    print(f"[!] {len(_failed)} molecule(s) failed:")
    display(_failed[["job_name", "likely_cause", "suggested_fix"]])
"""

VIEW = """# @title 7. Look at one molecule
@@GATE_LATER@@
JOB_NAME = ""  # @param {type:"string"}
# @markdown - **JOB_NAME**: leave empty for the best-ranked molecule, or type a name from Step 6. Replicate runs are named `name_seed1`, `name_seed2`.

from IPython.display import HTML, display
from boltz2nb import batch as B
B.set_work_root("@@ROOT@@")

try:
    manifest = B.current_manifest()
    shown, card = B.job_result_html(manifest, str(JOB_NAME).strip(), metric="affinity_probability_binary")
except B.SpecError as e:
    raise B.Stop(str(e)) from None
display(HTML(card))
"""

EXPORT = """# @title 8. Download or save the results
# @markdown Packs the job list, every molecule's structure, scores and logs, and the ranking table into one ZIP.
@@GATE_LATER@@
EXPORT_NAME = "boltz2_screen"  # @param {type:"string"}
DOWNLOAD_ZIP = True  # @param {type:"boolean"}
SAVE_TO_DRIVE = False  # @param {type:"boolean"}
# @markdown - **SAVE_TO_DRIVE**: also copy the ZIP to `MyDrive/boltz_screen/exports` (asks for Drive access the first time).

import os, shutil
from pathlib import Path
from boltz2nb import batch as B
B.set_work_root("@@ROOT@@")

try:
    manifest = B.current_manifest()
except B.SpecError as e:
    raise B.Stop(str(e)) from None
zip_path = B.create_export_zip(manifest, export_name=str(EXPORT_NAME).strip() or "boltz2_screen")
print(f"[✔] ZIP created: {zip_path} ({zip_path.stat().st_size / 1e6:.1f} MB)")
if SAVE_TO_DRIVE:
    from google.colab import drive
    if not os.path.isdir("/content/drive/MyDrive"):
        drive.mount("/content/drive")
    dest = Path("/content/drive/MyDrive/boltz_screen/exports")
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(zip_path, dest / zip_path.name)
    print(f"[✔] Copied to Google Drive: {dest / zip_path.name}")
if DOWNLOAD_ZIP:
    from google.colab import files
    files.download(str(zip_path))
"""


def build(text):
    return text.replace("@@GATE_FIRST@@", GATE_FIRST).replace("@@GATE_LATER@@", GATE_LATER).replace("@@ROOT@@", ROOT_DIR)


def md(text):
    return {"cell_type": "markdown", "metadata": {}, "source": text.splitlines(keepends=True)}


def cc(text):
    return {"cell_type": "code", "execution_count": None, "metadata": {"cellView": "form"}, "outputs": [],
            "source": build(text).splitlines(keepends=True)}


nb = {
    "cells": [md(INTRO), cc(SETUP), cc(TARGET), cc(COMPOUNDS), cc(SETTINGS), cc(RUN), cc(RANK), cc(VIEW), cc(EXPORT), CREDITS],
    "metadata": {"colab": {"name": "Boltz2_Ligand_Screen.ipynb", "provenance": []},
                 "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                 "language_info": {"name": "python"}},
    "nbformat": batch.get("nbformat", 4), "nbformat_minor": batch.get("nbformat_minor", 5),
}
out = ROOT / "screen" / "Boltz2_Ligand_Screen.ipynb"
out.parent.mkdir(exist_ok=True)
out.write_text(json.dumps(nb, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
print("written", out, len(nb["cells"]), "cells")
