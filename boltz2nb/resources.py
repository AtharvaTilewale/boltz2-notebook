"""Warnings for jobs that are likely to run out of memory on a Colab GPU."""
from __future__ import annotations

import functools
import re
import subprocess
import sys

LARGE_RESIDUES = 1000
T4_LIGAND_RESIDUES = 500


@functools.lru_cache(maxsize=1)
def current_gpu() -> str:
    """The GPU model ('' without one), asked once per session. nvidia-smi answers in a fraction of a second; importing torch for this
    would hold up the form's first check by several seconds, so torch is only asked when it is already loaded."""
    torch = sys.modules.get("torch")
    if torch is not None:
        try:
            return torch.cuda.get_device_name(0) if torch.cuda.is_available() else ""
        except Exception:  # noqa: BLE001
            return ""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], capture_output=True, text=True, timeout=5)
        return out.stdout.strip().splitlines()[0].strip() if out.returncode == 0 and out.stdout.strip() else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def memory_warnings(polymer_residues: int, has_ligand: bool, gpu: str | None) -> list[str]:
    n = int(polymer_residues or 0)
    if n >= LARGE_RESIDUES:
        return [f"{n} protein/DNA/RNA residues: jobs of 1,000 residues or more often run out of memory on every Colab GPU (T4, L4, A100), "
                "also with fewer MSA sequences. Predict the chains or domains that matter instead of the whole complex."]
    if has_ligand and gpu and re.search(r"\bT4\b", gpu) and n >= T4_LIGAND_RESIDUES:      # Tesla T4, not a T400
        return [f"{n} residues with a ligand on a T4 GPU: jobs of this size often run out of memory there, mostly in the affinity step. "
                "An L4 or A100 runtime (Runtime > Change runtime type) has more memory."]
    return []
