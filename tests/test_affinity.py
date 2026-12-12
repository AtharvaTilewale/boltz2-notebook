"""Boltz-2's affinity limits are applied when a job is built, not after the MSA step of a GPU run."""
from pathlib import Path

import pandas as pd
import pytest

from boltz2nb import batch
from boltz2nb.affinity import MAX_HEAVY_ATOMS, TRAINED_MAX_HEAVY_ATOMS, affinity_issues, heavy_atom_count
from boltz2nb.yaml_builder import SpecError, build_yaml, pop_warnings, simple_spec

SEQ = "MKTAYIAKQRQISFVKSHFSRQ"
HUGE = "C" * (MAX_HEAVY_ATOMS + 2)
LARGE = "C" * (TRAINED_MAX_HEAVY_ATOMS + 4)


@pytest.fixture(autouse=True)
def work_root(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHON_FOR_FAKE", __import__("sys").executable)
    batch.set_work_root(tmp_path / "boltz_batch")
    batch.ensure_workspace()


def doc_for(smiles, **kw):
    return build_yaml(simple_spec(SEQ, ligand_smiles=smiles, affinity=True, msa="empty", **kw))


def test_heavy_atoms_are_counted():
    assert heavy_atom_count("CC(=O)Oc1ccccc1C(=O)O") == 13
    assert heavy_atom_count("not a smiles") is None


def test_no_affinity_no_findings():
    assert affinity_issues(build_yaml(simple_spec(SEQ, ligand_smiles=HUGE, msa="empty"))) == ([], [])


def test_a_ligand_above_the_limit_is_an_error_and_one_above_training_a_warning():
    errors, warnings = affinity_issues({"sequences": [{"protein": {"id": ["A"], "sequence": SEQ}},
                                                       {"ligand": {"id": ["B"], "smiles": HUGE}}],
                                        "properties": [{"affinity": {"binder": "B"}}]})
    assert len(errors) == 1 and str(len(HUGE)) in errors[0] and str(MAX_HEAVY_ATOMS) in errors[0] and not warnings
    errors, warnings = affinity_issues({"sequences": [{"protein": {"id": ["A"], "sequence": SEQ}},
                                                       {"ligand": {"id": ["B"], "smiles": LARGE}}],
                                        "properties": [{"affinity": {"binder": "B"}}]})
    assert not errors and len(warnings) == 1 and "trained" in warnings[0]


def test_the_builder_refuses_and_warns_like_the_engine_would():
    with pytest.raises(SpecError, match="heavy atoms"):
        doc_for(HUGE)
    doc = doc_for(LARGE)
    assert any("may be inaccurate" in w for w in pop_warnings(doc))
    assert pop_warnings(doc_for("CC(=O)Oc1ccccc1C(=O)O")) == []


def test_affinity_is_refused_with_dna_or_rna_and_for_a_binder_that_is_not_a_ligand():
    with pytest.raises(SpecError, match="not for DNA or RNA"):
        doc_for("CCO", dna=["ACGTACGT"])
    with pytest.raises(SpecError, match="not for DNA or RNA"):
        build_yaml({"sequences": [{"type": "rna", "data": {"id": ["A"], "sequence": "ACGUACGU"}},
                                  {"type": "ligand", "data": {"id": ["B"], "smiles": "CCO"}}],
                    "properties": {"affinity_binder": "B"}})
    errors, _ = affinity_issues({"sequences": [{"protein": {"id": ["A"], "sequence": SEQ}},
                                               {"ligand": {"id": ["B"], "smiles": "CCO"}}],
                                 "properties": [{"affinity": {"binder": "A"}}]})
    assert errors and "small-molecule ligand" in errors[0]
    build_yaml(simple_spec(SEQ, dna=["ACGTACGT"], msa="empty"))                # the structure of a protein-DNA job is still fine


def test_a_protein_free_affinity_job_is_only_a_warning():
    doc = build_yaml({"sequences": [{"type": "ligand", "data": {"id": ["B"], "smiles": "CCO"}}], "properties": {"affinity_binder": "B"}})
    assert any("no protein chain" in w for w in pop_warnings(doc))


def test_batch_switches_an_implied_affinity_off_for_dna_or_rna_jobs_but_refuses_an_explicit_one(tmp_path):
    csv = tmp_path / "in.csv"
    pd.DataFrame([{"job_name": "implied", "protein_sequence": SEQ, "dna_sequence": "ACGTACGT", "ligand_smiles": "CCO", "binder": "C"},
                  {"job_name": "asked", "protein_sequence": SEQ, "dna_sequence": "ACGTACGT", "ligand_smiles": "CCO", "binder": "C",
                   "affinity": "true"}]).to_csv(csv, index=False)
    df = pd.read_csv(batch.build_manifest_from_csv(str(csv)), dtype=str).fillna("").set_index("job_name")
    assert df.loc["implied", "validation"] == "" and "properties" not in Path(df.loc["implied", "yaml_path"]).read_text()
    assert "not for DNA or RNA" in df.loc["implied", "build_warnings"]
    assert "not for DNA or RNA" in df.loc["asked", "validation"]


def test_batch_drops_an_implied_affinity_for_a_ligand_boltz_refuses_but_not_an_explicit_one(tmp_path):
    csv = tmp_path / "in.csv"
    pd.DataFrame([{"job_name": "implied", "protein_sequence": SEQ, "ligand_smiles": HUGE, "binder": "B"},
                  {"job_name": "asked", "protein_sequence": SEQ, "ligand_smiles": HUGE, "binder": "B", "affinity": "true"},
                  {"job_name": "large", "protein_sequence": SEQ, "ligand_smiles": LARGE, "binder": "B"}]).to_csv(csv, index=False)
    m = batch.build_manifest_from_csv(str(csv))
    df = pd.read_csv(m, dtype=str).fillna("").set_index("job_name")
    assert df.loc["implied", "validation"] == "" and "properties" not in Path(df.loc["implied", "yaml_path"]).read_text()
    assert "Affinity was switched off" in df.loc["implied", "build_warnings"]
    assert "heavy atoms" in df.loc["asked", "validation"] and df.loc["asked", "status"] == "FAILED"
    pre = batch.preflight_manifest(str(m)).set_index("job_name")
    assert "may be inaccurate" in pre.loc["large", "warnings"] and bool(pre.loc["large", "ready_to_run"])
    assert "Affinity was switched off" in pre.loc["implied", "warnings"]
    assert not pre.loc["asked", "ready_to_run"]


def test_a_yaml_job_written_by_hand_gets_the_same_checks(tmp_path):
    y = tmp_path / "y"
    y.mkdir()
    (y / "big.yaml").write_text(f"version: 1\nsequences:\n- protein: {{id: [A], sequence: {SEQ}, msa: empty}}\n"
                                f"- ligand: {{id: [B], smiles: '{HUGE}'}}\nproperties:\n- affinity: {{binder: B}}\n")
    m = batch.build_manifest_from_yaml_dir(str(y))
    assert "heavy atoms" in batch.validate_manifest(str(m)).loc[0, "problems"]
    assert not batch.preflight_manifest(str(m)).loc[0, "ready_to_run"]
