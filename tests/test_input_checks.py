"""Checks that stop an input Boltz would reject before the job starts, the GPU check of the run cell and the batch, and the memory
warnings."""
import runpy
from pathlib import Path

import pytest
import yaml

from boltz2nb import msa_cache, resources, runner
from boltz2nb.run_params import DEFAULTS, validate_run_params
from boltz2nb.yaml_builder import SpecError, build_yaml, dump_yaml, needs_msa_server

ROOT = Path(__file__).resolve().parents[1]
#            1234567890
CYS_AT_5 = "MKTACYIAKQ"          # residue 5 is a cysteine, residue 3 a threonine


def protein(chain, seq=CYS_AT_5, msa=None):
    data = {"id": [chain], "sequence": seq}
    if msa is not None:
        data["msa"] = msa
    return {"type": "protein", "data": data}


def ligand(chain, ccd="SAH"):
    return {"type": "ligand", "data": {"id": [chain], "ccd": ccd}}


def payload(*seqs, **constraints):
    return {"sequences": list(seqs), "constraints": constraints}


# ------------------------------------------------------------------------------------------------ bond constraints
def test_a_bond_on_an_atom_the_residue_lacks_is_stopped_and_names_the_residue():
    p = payload(protein("A"), ligand("B"), bonds=[{"chain1": "A", "res1": 3, "atom1": "SG", "chain2": "B", "res2": 1, "atom2": "C1"}])
    with pytest.raises(SpecError) as e:
        build_yaml(p)
    assert "residue 3 of chain A is THR (T)" in str(e.value) and "no atom 'SG'" in str(e.value) and "OG1" in str(e.value)
    p["constraints"]["bonds"][0]["res1"] = 5                                   # the cysteine
    assert build_yaml(p)["constraints"][0]["bond"]["atom1"] == ["A", 5, "SG"]


def test_a_bond_beyond_the_chain_or_with_a_word_for_the_residue_is_stopped():
    for res, match in ((11, "has 10 residues"), ("5A", "not a residue number"), (0, "start at 1")):
        p = payload(protein("A"), ligand("B"), bonds=[{"chain1": "A", "res1": res, "atom1": "SG", "chain2": "B", "res2": 1, "atom2": "C1"}])
        with pytest.raises(SpecError, match=match):
            build_yaml(p)


def test_a_bond_on_a_modified_residue_is_left_to_its_ccd_entry():
    p = payload({"type": "protein", "data": {"id": ["A"], "sequence": CYS_AT_5, "modifications": [{"position": 3, "ccd": "TPO"}]}},
                ligand("B"), bonds=[{"chain1": "A", "res1": 3, "atom1": "P", "chain2": "B", "res2": 1, "atom2": "C1"}])
    assert build_yaml(p)["constraints"][0]["bond"]["atom1"] == ["A", 3, "P"]


def test_a_ligand_is_one_residue_in_a_bond():
    p = payload(protein("A"), ligand("B"), bonds=[{"chain1": "A", "res1": 5, "atom1": "SG", "chain2": "B", "res2": 2, "atom2": "C1"}])
    with pytest.raises(SpecError, match="use residue 1"):
        build_yaml(p)


# ------------------------------------------------------------------------------------------------ pocket and contact tokens
def test_a_word_where_a_residue_number_belongs_is_stopped():
    """Boltz fails with "unsupported operand type(s) for -: 'str' and 'int'" for a protein token given as text."""
    p = payload(protein("A"), ligand("B"), pockets=[{"binder": "B", "contacts": [{"chain": "A", "ref": "CYS5"}]}])
    with pytest.raises(SpecError, match="give a residue number"):
        build_yaml(p)
    p = payload(protein("A"), ligand("B"), contacts=[{"chain1": "A", "ref1": "12", "chain2": "B", "ref2": "C1"}])
    with pytest.raises(SpecError, match="has 10 residues"):
        build_yaml(p)


def test_a_ligand_token_is_an_atom_name():
    p = payload(protein("A"), ligand("B"), contacts=[{"chain1": "A", "ref1": "5", "chain2": "B", "ref2": "1"}])
    with pytest.raises(SpecError, match="atom names"):
        build_yaml(p)
    p["constraints"]["contacts"][0]["ref2"] = "C1"
    assert build_yaml(p)["constraints"][0]["contact"] == {"token1": ["A", 5], "token2": ["B", "C1"]}


# ------------------------------------------------------------------------------------------------ MSA settings
def test_uploaded_and_server_msas_cannot_be_mixed():
    with pytest.raises(SpecError, match="cannot mix uploaded and server MSAs"):
        build_yaml(payload(protein("A", msa="/x/a.a3m"), protein("B", "MKTAYIAKQRQ")))
    build_yaml(payload(protein("A", msa="/x/a.a3m"), protein("B", "MKTAYIAKQRQ", msa="empty")))      # an upload and None: accepted


def test_copies_of_a_sequence_need_the_same_msa_setting():
    with pytest.raises(SpecError, match="same sequence but different MSA settings"):
        build_yaml(payload(protein("A"), protein("B", msa="empty")))
    build_yaml(payload(protein("A"), protein("B")))


def test_the_server_is_asked_whenever_a_chain_has_no_msa_of_its_own():
    """Boltz fails with "Missing MSA's in input and --use_msa_server flag not set" when one chain is None and another Auto."""
    doc = build_yaml(payload(protein("A"), protein("B", "MKTAYIAKQRQ", msa="empty")))
    assert needs_msa_server(doc) and needs_msa_server(dump_yaml(doc))
    assert not needs_msa_server(build_yaml(payload(protein("A", msa="empty"))))
    assert not needs_msa_server(build_yaml(payload(protein("A", msa="/x/a.a3m"), protein("B", "MKTAYIAKQRQ", msa="empty"))))
    assert not needs_msa_server(build_yaml(payload(ligand("B"))))


def test_an_uploaded_a3m_for_another_sequence_or_with_odd_characters_is_flagged(tmp_path):
    good = tmp_path / "good.a3m"
    good.write_text(f">query\n{CYS_AT_5}\n>hit\nMK-ACyYIAKQ\n")
    doc = build_yaml(payload(protein("A", msa=str(good))))
    assert not doc.get("_warnings")
    other = tmp_path / "other.a3m"
    other.write_text(">query\nMKTAYIAKQRQ\n>hit\nMKTA.YIAKQRQ\n")
    warnings = build_yaml(payload(protein("A", msa=str(other))))["_warnings"]
    assert any("not the chain's sequence" in w for w in warnings) and any("characters Boltz cannot read (.)" in w for w in warnings)


# ------------------------------------------------------------------------------------------------ run settings
def test_the_seed_must_fit_numpy():
    assert validate_run_params(dict(DEFAULTS, job_name="j", seed=2**32 - 1)) == []
    assert any("seed" in p for p in validate_run_params(dict(DEFAULTS, job_name="j", seed=5000000000)))


# ------------------------------------------------------------------------------------------------ GPU
@pytest.fixture()
def no_gpu(monkeypatch):
    monkeypatch.delenv("BOLTZ2NB_ASSUME_GPU", raising=False)
    monkeypatch.setattr(runner, "gpu_info", lambda: {"cuda_available": False})


def test_a_job_without_a_gpu_is_refused_unless_it_asks_for_the_cpu(no_gpu):
    problem = runner.gpu_problem(dict(DEFAULTS))
    assert problem.startswith("This runtime has no GPU.") and "Change runtime type" in problem
    assert runner.gpu_problem(dict(DEFAULTS, accelerator="cpu")) is None


def test_the_run_cell_stops_before_calling_the_engine_without_a_gpu(no_gpu, tmp_path, monkeypatch):
    from boltz2nb.run_params import serialize_run_params
    from boltz2nb.yaml_builder import simple_spec, write_yaml
    base = tmp_path / "boltz_data"
    write_yaml(build_yaml(simple_spec(CYS_AT_5, ligand_ccd="SAH")), base / "params.yaml")
    (base / "run_params.txt").write_text(serialize_run_params(dict(DEFAULTS, job_name="demo")))
    monkeypatch.setenv("BOLTZ2NB_BASE_DIR", str(base))
    called = tmp_path / "engine_was_called"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "boltz").write_text(f"#!/bin/sh\ntouch {called}\n")
    (bindir / "boltz").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{__import__('os').environ['PATH']}")
    with pytest.raises(RuntimeError, match="no GPU.*not started"):
        runpy.run_path(str(ROOT / "scripts" / "common" / "Boltz_Run.py"))
    assert not called.exists() and not (base / "demo").exists()


def test_a_batch_without_a_gpu_starts_no_job(no_gpu, tmp_path):
    from boltz2nb import batch
    with pytest.raises(RuntimeError, match="No job was started"):
        batch.run_manifest(str(tmp_path / "manifest.csv"), {})


# ------------------------------------------------------------------------------------------------ memory warnings
def test_memory_warnings_follow_what_failed_in_users_runs():
    assert resources.memory_warnings(400, True, "Tesla T4") == []
    assert "T4" in resources.memory_warnings(650, True, "Tesla T4")[0]
    assert resources.memory_warnings(650, False, "Tesla T4") == [] and resources.memory_warnings(650, True, "NVIDIA L4") == []
    assert resources.memory_warnings(650, True, "NVIDIA T400 4GB") == []      # a T400 is not a T4
    big = resources.memory_warnings(1200, False, "NVIDIA A100-SXM4-40GB")
    assert big and "chains or domains" in big[0] and "fewer MSA sequences" in big[0]


# ------------------------------------------------------------------------------------------------ MSA cache
def test_the_msa_cache_files_each_msa_under_its_own_sequence(tmp_path):
    """Boltz numbers entities over all types in input order, one per distinct sequence, and writes MSA files for server chains only."""
    seq_a, seq_b, seq_c = "MKTAYIAKQRQ", "GSHMLEDPV", "MADEEKLPPG"
    doc = {"version": 1, "sequences": [
        {"ligand": {"id": "L", "ccd": "SAH"}},                       # entity 0
        {"protein": {"id": "A", "sequence": seq_a}},                # entity 1 (server)
        {"protein": {"id": "B", "sequence": seq_b, "msa": "empty"}},  # entity 2 (no MSA file)
        {"protein": {"id": "C", "sequence": seq_a}},                # same as A: entity 1 again
        {"protein": {"id": "D", "sequence": seq_c}},                # entity 3 (server)
    ]}
    assert msa_cache.server_msa_entities(doc) == [(1, seq_a), (3, seq_c)]
    y = tmp_path / "job.yaml"
    y.write_text(yaml.safe_dump(doc))
    msa = tmp_path / "out" / "boltz_results_job" / "msa"
    msa.mkdir(parents=True)
    for k, s in ((1, seq_a), (3, seq_c)):
        (msa / f"job_{k}.csv").write_text(f"key,sequence\n-1,{s}\n")
    stored = msa_cache.store(y, tmp_path / "out", tmp_path / "cache")
    assert len(stored) == 2
    for s in (seq_a, seq_c):
        assert msa_cache.lookup(tmp_path / "cache", s).read_text().endswith(s + "\n")
    assert msa_cache.lookup(tmp_path / "cache", seq_b) is None
