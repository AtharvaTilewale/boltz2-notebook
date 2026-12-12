"""The Batch and Ligand screen notebooks are built by tools/build_*_notebook.py: the committed files must be what the scripts produce."""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BATCH = "batch/Boltz2_Batch_v1_beta.ipynb"
SCREEN = "screen/Boltz2_Ligand_Screen.ipynb"


def test_notebooks_match_their_build_scripts(tmp_path):
    for rel in (BATCH, SCREEN):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    for script in ("build_batch_notebook.py", "build_screen_notebook.py"):  # batch first: the screen notebook copies from it
        subprocess.run([sys.executable, str(ROOT / "tools" / script), str(tmp_path)], check=True, capture_output=True)
    for rel in (BATCH, SCREEN):
        assert (tmp_path / rel).read_text(encoding="utf-8") == (ROOT / rel).read_text(encoding="utf-8"), (
            f"{rel} differs from its build script: change the script and rebuild, do not edit the notebook by hand")


def test_batch_and_screen_notebooks_fetch_the_current_code():
    import json
    for rel in (BATCH, SCREEN):
        src = "\n".join("".join(c["source"]) for c in json.loads((ROOT / rel).read_text(encoding="utf-8"))["cells"])
        assert 'NOTEBOOK_VERSION = "main"' in src, f"{rel}: a release tag that lacks this notebook's code would break it"


def test_setup_moves_an_existing_copy_of_the_code_to_the_chosen_version():
    """A runtime that already holds the code of an older release must not keep it (the screen notebook would lack its module)."""
    import json
    for rel in (BATCH, SCREEN):
        src = "\n".join("".join(c["source"]) for c in json.loads((ROOT / rel).read_text(encoding="utf-8"))["cells"])
        assert 'elif os.path.isdir(REPO + "/.git")' in src and '"checkout", "--quiet", "--force", "FETCH_HEAD"' in src, rel
