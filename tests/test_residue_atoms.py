"""boltz2nb/residue_atoms.py is generated from the engine; it must stay what the engine builds."""
import importlib.util

import pytest

from boltz2nb.residue_atoms import LETTER_TO_RESIDUE, REF_ATOMS


def test_every_letter_maps_to_a_residue_with_atoms():
    for etype, table in LETTER_TO_RESIDUE.items():
        for letter, name in table.items():
            assert name in REF_ATOMS, (etype, letter, name)
    assert REF_ATOMS["CYS"][-1] == "SG" and "NZ" in REF_ATOMS["LYS"] and "OXT" not in REF_ATOMS["GLY"]


@pytest.mark.skipif(importlib.util.find_spec("boltz") is None, reason="the Boltz engine is not installed")
def test_the_table_matches_the_installed_engine():
    from boltz.data import const
    assert {k: tuple(v) for k, v in const.ref_atoms.items() if k not in ("PAD", "-")} == REF_ATOMS
    assert {k: v for k, v in const.prot_letter_to_token.items() if k != "-"} == LETTER_TO_RESIDUE["protein"]
    assert dict(const.dna_letter_to_token) == LETTER_TO_RESIDUE["dna"] and dict(const.rna_letter_to_token) == LETTER_TO_RESIDUE["rna"]
