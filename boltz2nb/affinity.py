"""What Boltz-2's affinity module can and cannot be asked: checks on a finished YAML before a GPU is spent on it.

Limits are Boltz's own (boltz/data/parse/schema.py): a ligand with more than 128 heavy atoms is refused, and one with more than 56
(the largest ligand in training) gets a warning that the value may be inaccurate. Boltz only says so after the MSA step, so a screen
of many ligands would find out one failed job at a time; here the same limits are applied when the job list is built.

The module was trained on protein-small-molecule complexes and only scores a small-molecule ligand. So an affinity request is refused
when the binder is not a ligand, and when the complex holds DNA or RNA; with no protein chain at all the value is not reliable,
which is reported as a warning.
"""
from __future__ import annotations

from typing import Any

TRAINED_MAX_HEAVY_ATOMS = 56
MAX_HEAVY_ATOMS = 128


def heavy_atom_count(smiles: str) -> int | None:
    """Heavy atoms of a SMILES, or None when RDKit is missing or cannot read it (the caller then skips the size checks)."""
    from .ligand import describe_smiles
    d = describe_smiles(str(smiles))
    return int(d["heavy_atoms"]) if d.get("valid") else None


def _binder_ids(doc: dict[str, Any]) -> list[str]:
    props = doc.get("properties") or []
    out: list[str] = []
    for item in props if isinstance(props, list) else []:
        aff = item.get("affinity") if isinstance(item, dict) else None
        if isinstance(aff, dict) and aff.get("binder"):
            out.append(str(aff["binder"]))
    return out


def _entities(doc: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for s in doc.get("sequences", []) or []:
        if isinstance(s, dict) and len(s) == 1:
            (etype, body), = s.items()
            out.append((str(etype).lower(), body or {}))
    return out


def _ids(body: dict[str, Any]) -> list[str]:
    cid = body.get("id")
    return [str(c) for c in (cid if isinstance(cid, list) else [cid]) if c is not None]


def affinity_issues(doc: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(errors, warnings) for the affinity request of a Boltz YAML document; both empty when it asks for none.

    Errors are things Boltz would refuse; warnings are things it runs but whose result should not be trusted."""
    binders = _binder_ids(doc)
    if not binders:
        return [], []
    errors: list[str] = []
    warnings: list[str] = []
    entities = _entities(doc)
    for binder in binders:
        kinds_of_binder = {etype for etype, body in entities if binder in _ids(body)}
        if kinds_of_binder and "ligand" not in kinds_of_binder:
            errors.append(f"Affinity can only be computed for a small-molecule ligand, but {binder} is a "
                          f"{'/'.join(sorted(kinds_of_binder))} chain.")
        for etype, body in entities:
            if etype != "ligand" or binder not in _ids(body):
                continue
            smiles = str(body.get("smiles") or "")
            n = heavy_atom_count(smiles) if smiles else None
            if n is None:
                continue
            if n > MAX_HEAVY_ATOMS:
                errors.append(f"Ligand {binder} has {n} heavy atoms; Boltz-2 affinity supports at most {MAX_HEAVY_ATOMS}. "
                              "Turn affinity off for this job (the structure can still be predicted).")
            elif n > TRAINED_MAX_HEAVY_ATOMS:
                warnings.append(f"Ligand {binder} has {n} heavy atoms; the affinity module was trained on ligands of up to "
                                f"{TRAINED_MAX_HEAVY_ATOMS}, so its value may be inaccurate.")
    kinds = {etype for etype, _ in entities}
    if kinds & {"dna", "rna"}:
        errors.append("Affinity is only available for a small-molecule ligand bound to a protein, not for DNA or RNA: remove the "
                      "DNA/RNA chains or turn affinity off for this job (the structure can still be predicted).")
    elif "protein" not in kinds:
        warnings.append("Affinity was trained on a small molecule bound to a protein; there is no protein chain here, so its value is not reliable.")
    return errors, warnings
