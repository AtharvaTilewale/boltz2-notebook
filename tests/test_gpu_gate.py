"""Without a GPU runtime no cell of the notebooks runs: each code cell checks for a GPU first and stops before doing anything else.

The cells run in a real IPython shell (the notebook runner of test_notebooks_offline); `nvidia-smi` is replaced by a stand-in.
"""
import json
import os
from pathlib import Path

import pytest
from test_notebooks_offline import Runner  # tests/ is on sys.path; no package

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOKS = ("Boltz2.ipynb", "colab/v2/Boltz2_V2.0.0.ipynb", "colab/v1/Boltz2_v1.0.0.ipynb", "batch/Boltz2_Batch_v1_beta.ipynb", "screen/Boltz2_Ligand_Screen.ipynb")
CHECK_START = "# A GPU runtime is required. This is checked first; without a GPU the cell stops here and nothing below runs.\n"


def code_cells(notebook):
    return [(i, "".join(c["source"])) for i, c in enumerate(json.loads((ROOT / notebook).read_text(encoding="utf-8"))["cells"])
            if c["cell_type"] == "code"]


def _nvidia_smi(tmp_path, monkeypatch, listing: str | None, code: int = 0):
    """`nvidia-smi -L` as a runtime answers it. None: the command fails (a CPU runtime)."""
    bindir = tmp_path / "smi"
    bindir.mkdir(exist_ok=True)
    exe = bindir / "nvidia-smi"
    exe.write_text(f"#!/bin/sh\necho '{listing}'\nexit {code}\n" if listing is not None else
                   "#!/bin/sh\necho 'NVIDIA-SMI has failed because it could not communicate with the NVIDIA driver.' >&2\nexit 9\n")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("BOLTZ2NB_ASSUME_GPU", raising=False)


@pytest.fixture
def runner(tmp_path, monkeypatch):
    r = Runner(tmp_path, monkeypatch)
    yield r
    r.close()


@pytest.mark.parametrize("notebook", NOTEBOOKS)
def test_every_code_cell_checks_for_a_gpu_before_anything_else(notebook):
    for index, src in code_cells(notebook):
        lines = src.splitlines(keepends=True)
        assert CHECK_START in lines, f"cell {index} of {notebook} has no GPU check"
        before = lines[:lines.index(CHECK_START)]
        assert all(ln.lstrip().startswith("#") for ln in before), f"cell {index} of {notebook} runs code before the GPU check: {before}"


@pytest.mark.parametrize("notebook", NOTEBOOKS[1:])
def test_without_a_gpu_no_cell_runs(runner, tmp_path, monkeypatch, notebook):
    _nvidia_smi(tmp_path, monkeypatch, None)
    out = runner.run(notebook, 1, expect_error="GPURuntimeRequired")
    assert "No GPU runtime connected" in runner.last_html and "Change runtime type" in runner.last_html
    assert "[✘] No GPU runtime is connected, so nothing was installed" in out and "Traceback" not in out
    assert not (runner.content / "boltz_data").exists() and not (runner.content / "boltz_batch").exists()      # nothing was set up
    for index, _ in code_cells(notebook)[1:]:
        later = runner.run(notebook, index, expect_error="GPURuntimeRequired")
        assert "this cell was not run" in later and "Traceback" not in later


def test_a_later_cell_stops_by_itself_even_if_the_first_was_never_run(runner, tmp_path, monkeypatch):
    _nvidia_smi(tmp_path, monkeypatch, None)
    out = runner.run("Boltz2.ipynb", 4, expect_error="GPURuntimeRequired")       # Run Boltz2 Engine, in a fresh shell
    assert "this cell was not run" in out and "No such file" not in out


def test_nvidia_smi_without_a_device_is_no_gpu(runner, tmp_path, monkeypatch):
    _nvidia_smi(tmp_path, monkeypatch, "No devices were found", code=6)
    runner.run("Boltz2.ipynb", 1, expect_error="GPURuntimeRequired")
    _nvidia_smi(tmp_path, monkeypatch, "No devices were found", code=0)
    runner.run("Boltz2.ipynb", 1, expect_error="GPURuntimeRequired")


def test_with_a_gpu_the_first_cell_names_it_and_goes_on(runner, tmp_path, monkeypatch):
    _nvidia_smi(tmp_path, monkeypatch, "GPU 0: Tesla T4 (UUID: GPU-0f2c7a1e-1111-2222-3333-444455556666)")
    out = runner.run("Boltz2.ipynb", 1)
    assert "[✔] GPU: Tesla T4" in out and (runner.content / "boltz_data" / "scripts").exists()
