import sys
from pathlib import Path

import pandas as pd
import pytest

from boltz2nb import batch, msa_cache
from boltz2nb.run_params import apply_profile


@pytest.fixture(autouse=True)
def work_root(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHON_FOR_FAKE", sys.executable)
    batch.set_work_root(tmp_path / "boltz_batch")
    batch.ensure_workspace()
    return batch.WORK_ROOT


def write_csv(path: Path, rows):
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def test_csv_manifest_and_validation(tmp_path):
    csv = write_csv(tmp_path / "in.csv", [
        {"job_name": "apo", "protein_sequence": "MKTAYIAK"},
        {"job_name": "holo", "protein_sequence": "MKTAYIAK", "ligand_smiles": "CC(=O)Oc1ccccc1C(=O)O", "binder": "L"},
        {"job_name": "complex", "protein_sequence": "MKTAYIAK:MKTAYIAK", "dna_sequence": "ACGT", "msa_mode": "none"},
        {"job_name": "bad", "protein_sequence": "MKT1"},
    ])
    m = batch.build_manifest_from_csv(str(csv))
    df = pd.read_csv(m, dtype=str).fillna("")
    assert list(df["job_name"]) == ["apo", "holo", "complex", "bad"]
    assert df.loc[3, "status"] == "FAILED" and "invalid characters" in df.loc[3, "validation"]
    holo = (Path(df.loc[1, "yaml_path"])).read_text()
    assert "id: [L]" in holo and "affinity" in holo and "binder: L" in holo
    cx = (Path(df.loc[2, "yaml_path"])).read_text()
    assert cx.count("protein:") == 2 and "dna:" in cx and "msa: empty" in cx
    rep = batch.validate_manifest(str(m))
    assert rep["valid"].tolist() == [True, True, True, False]
    pre = batch.preflight_manifest(str(m))
    assert "single-sequence" in pre.loc[2, "warnings"]


def test_fasta_manifest(tmp_path):
    fa = tmp_path / "s.fasta"
    fa.write_text(">p1 desc\nMKTAYIAK\n>p2\nMKTAY:IAKQ\n")
    m = batch.build_manifest_from_fasta(str(fa))
    df = pd.read_csv(m, dtype=str)
    assert list(df["job_name"]) == ["p1", "p2"] and df["validation"].isna().all()


def test_run_manifest_with_fake_boltz(tmp_path, fake_boltz):
    csv = write_csv(tmp_path / "in.csv", [
        {"job_name": "ok1", "protein_sequence": "MKTAYIAK", "ligand_smiles": "c1ccccc1O", "binder": "B", "affinity": "true"},
        {"job_name": "boom", "protein_sequence": "MKTFAILMEAK"},
        {"job_name": "ok2", "protein_sequence": "MKTAYIAK", "msa_mode": "none"},
    ])
    m = batch.build_manifest_from_csv(str(csv))
    params = apply_profile("fast", {"diffusion_samples": 2})
    df = batch.run_manifest(str(m), params, verbose=False)
    st = dict(zip(df["job_name"], df["status"]))
    assert st == {"ok1": "COMPLETED", "boom": "FAILED", "ok2": "COMPLETED"}
    summ = batch.summarize_manifest(str(m))
    ok1 = summ[summ.job_name == "ok1"].iloc[0]
    assert ok1["n_models"] == 2 and ok1["affinity_probability_binary"] == pytest.approx(0.379, abs=1e-3)
    assert ok1["ic50_um"] == pytest.approx(2.77, abs=0.01)
    ranked = batch.rank_results(summ, metric="affinity_probability_binary")
    assert list(ranked["job_name"]) == ["ok1"]
    ranked = batch.rank_results(summ, metric="confidence_score")
    assert set(ranked["job_name"]) == {"ok1", "ok2"}
    diag = batch.failure_diagnostics_table(str(m))
    assert diag.iloc[0]["job_name"] == "boom" and "memory" in diag.iloc[0]["likely_cause"]
    # resume: completed jobs are skipped, failed retried only when asked
    df2 = batch.run_manifest(str(m), dict(params, retry_failed=False), verbose=False)
    assert dict(zip(df2["job_name"], df2["status"]))["boom"] == "FAILED"
    ctx = batch.read_json(Path(df.loc[0, "job_dir"]) / "run_context.json")
    assert ctx["command"][0] == "boltz" and "--use_msa_server" in ctx["command"]
    ctx2 = batch.read_json(Path(df.loc[2, "job_dir"]) / "run_context.json")
    assert "--use_msa_server" not in ctx2["command"]
    z = batch.create_export_zip(str(m))
    assert z.exists() and z.stat().st_size > 0
    assert batch.manifest_overview(str(m))["COMPLETED"] == 2


def test_msa_cache_roundtrip(tmp_path, fake_boltz):
    from boltz2nb.runner import build_boltz_cmd, run_boltz
    from boltz2nb.yaml_builder import build_yaml, dump_yaml, simple_spec
    cache = tmp_path / "msa_cache"
    y = tmp_path / "j.yaml"
    y.write_text(dump_yaml(build_yaml(simple_spec(["MKTAYIAK", "PEPTIDE"]))))
    applied, msg = msa_cache.apply_cache(y, cache)
    assert not applied and "2/2" in msg[0]
    out = tmp_path / "out"
    run_boltz(build_boltz_cmd(y, out, {}), tmp_path / "log")
    stored = msa_cache.store(y, out, cache)
    assert len(stored) == 2
    applied, msg = msa_cache.apply_cache(y, cache)
    assert applied and "msa:" in y.read_text()
    cmd = build_boltz_cmd(y, out, {})
    assert "--use_msa_server" not in cmd


def test_notebook_contract_columns(tmp_path, fake_boltz):
    csv = write_csv(tmp_path / "in.csv", [
        {"job_name": "a", "protein_sequence": "MKTAYIAK"},
        {"job_name": "bad", "protein_sequence": "MKTAYIAK", "ligand_smiles": "C1CC", "binder": "B"},
    ])
    m = batch.build_manifest_from_csv(str(csv))
    df = pd.read_csv(m, dtype=str).fillna("")
    assert {"status_file", "stdout_log", "stderr_log", "yaml_path", "job_dir"} <= set(df.columns)
    val = batch.validate_manifest(str(m))
    assert list(val.columns) == ["job_name", "valid", "issue_count", "problems"]
    pre = batch.preflight_manifest(str(m), batch.apply_run_profile("fast", {"output_format": "cif"}))
    assert {"issue_count", "warning_count", "ready_to_run"} <= set(pre.columns)
    assert pre["ready_to_run"].tolist() == [True, False] or pre["ready_to_run"].tolist() == [True, True]
    params = batch.apply_run_profile("balanced")
    params.update({"output_format": "cif", "skip_completed": True, "retry_failed": False})
    res = batch.run_manifest(str(m), params, verbose=False)
    assert dict(zip(res["job_name"], res["status"]))["a"] == "COMPLETED"
    ctx = batch.read_json(Path(res.loc[0, "job_dir"]) / "run_context.json")
    assert ctx["command"][ctx["command"].index("--output_format") + 1] == "mmcif"
    summ = batch.summarize_manifest(str(m))
    assert {"rank_metric", "rank_direction", "model_format", "model_path"} <= set(summ.columns)
    assert summ["rank_metric"].iloc[0] in ("iptm", "confidence_score")
    assert len(batch.rank_results(summ, metric="auto", status_filter="ALL")) >= 1
    assert batch.discover_uploads() == {} or isinstance(batch.discover_uploads(), dict)
    p = batch.save_uploaded_file("x.csv", b"job_name\n", category="tables")
    assert Path(p).exists() and "inputs/tables" in p
    diag = batch.failure_diagnostics_table(str(m))
    assert "bad" in diag["job_name"].tolist()


def test_shim_reexports():
    import importlib.util
    spec = importlib.util.spec_from_file_location("Batch_Utils", Path(__file__).resolve().parents[1] / "scripts" / "batch_utils.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for name in ("run_manifest", "apply_run_profile", "discover_uploads", "save_uploaded_file", "capture_run_context",
                 "build_manifest_from_fasta", "create_export_zip", "failure_diagnostics_table"):
        assert callable(getattr(mod, name)), name


def test_job_names_from_headers_are_safe_folder_names(tmp_path):
    """A FASTA header can be arbitrarily long; the job name becomes a folder, so it must stay within filesystem limits."""
    from boltz2nb.batch import MAX_JOB_NAME, build_manifest_from_fasta, slugify

    assert len(slugify("x" * 500)) == MAX_JOB_NAME
    assert slugify("../etc/passwd") == "etc_passwd" and slugify("..") == "job" and slugify("") == "job"
    assert slugify(">sp|P1|ONE first") == "sp_P1_ONE_first"
    f = tmp_path / "long.fasta"
    f.write_text(">" + "h" * 400 + "\nMKTAYIAK\n")
    import pandas as pd
    df = pd.read_csv(build_manifest_from_fasta(str(f), "m"))     # used to raise OSError: File name too long
    assert len(df) == 1 and len(df.iloc[0]["job_name"]) <= MAX_JOB_NAME


# ----------------------------------------------------------------- notebook helpers (Step 2-7 of the batch notebook)
def test_profile_choice_is_not_overwritten():
    """Picking 'fast' or 'scientific' must change the run; the individual values apply only to the custom profile."""
    fast = batch.batch_run_params("fast", custom={"recycling_steps": 9, "sampling_steps": 999})
    assert (fast["recycling_steps"], fast["sampling_steps"], fast["max_msa_seqs"]) == (2, 50, 256)
    sci = batch.batch_run_params("scientific")
    assert (sci["diffusion_samples"], sci["use_potentials"], sci["recycling_steps"]) == (5, True, 5)
    custom = batch.batch_run_params("custom", custom={"recycling_steps": 4, "sampling_steps": 120, "diffusion_samples": 2})
    assert (custom["recycling_steps"], custom["sampling_steps"], custom["diffusion_samples"]) == (4, 120, 2)
    out = batch.batch_run_params("fast", output_format="cif", retry_failed=True)
    assert out["output_format"] == "mmcif" and out["retry_failed"] is True and out["skip_completed"] is True
    with pytest.raises(ValueError, match="sampling_steps"):
        batch.batch_run_params("custom", custom={"sampling_steps": 5})
    with pytest.raises(ValueError, match="Unknown profile"):
        batch.batch_run_params("turbo")


def test_uploaded_file_is_found_by_its_bare_name(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    saved = batch.save_uploaded_file("jobs.csv", b"job_name,protein_sequence\nx,MKTAYIAK\n", category="tables")
    assert batch.find_input("jobs.csv") == Path(saved).resolve()
    assert batch.find_input(saved) == Path(saved).resolve()
    with pytest.raises(batch.SpecError, match="Could not find 'nope.csv'"):
        batch.find_input("nope.csv")
    with pytest.raises(batch.SpecError, match="No input given"):
        batch.find_input("  ")


def test_pick_job_file_and_input_kind(tmp_path):
    assert batch.pick_job_file(["/x/t.pdb", "/x/jobs.CSV", "/x/a.a3m"]) == "/x/jobs.CSV"
    with pytest.raises(batch.SpecError, match="None of the uploaded files"):
        batch.pick_job_file(["/x/t.pdb"])
    with pytest.raises(batch.SpecError, match="More than one job file"):
        batch.pick_job_file(["/x/a.csv", "/x/b.fasta"])
    assert [batch.input_kind(n) for n in ("a.csv", "b.fa", "c.FASTA", "d.zip")] == ["csv", "fasta", "fasta", "yaml_zip"]
    assert batch.input_kind(tmp_path) == "yaml_dir"
    with pytest.raises(batch.SpecError, match="Don't know how to read 'e.xlsx'"):
        batch.input_kind("e.xlsx")


def test_a_second_yaml_zip_does_not_inherit_the_first(tmp_path):
    import zipfile
    def make_zip(name, jobs):
        z = tmp_path / name
        with zipfile.ZipFile(z, "w") as f:
            for j in jobs:
                f.writestr(f"{j}.yaml", "version: 1\nsequences:\n  - protein:\n      id: [A]\n      sequence: MKTAYIAK\n")
        return z
    m1 = batch.build_manifest_auto(make_zip("one.zip", ["a", "b"]), manifest_name="one")
    m2 = batch.build_manifest_auto(make_zip("two.zip", ["c"]), manifest_name="two")
    assert list(pd.read_csv(m1)["job_name"]) == ["a", "b"]
    assert list(pd.read_csv(m2)["job_name"]) == ["c"]


def test_state_remembers_the_job_list_and_settings(tmp_path):
    with pytest.raises(batch.SpecError, match="Run Step 2 first"):
        batch.current_manifest()
    with pytest.raises(batch.SpecError, match="Run Step 3 first"):
        batch.load_run_params()
    csv = write_csv(tmp_path / "in.csv", [{"job_name": "a", "protein_sequence": "MKTAYIAK"}])
    m = batch.build_manifest_auto(csv, manifest_name="mine")
    assert batch.current_manifest() == str(m)                                 # newest on disk
    batch.save_state(manifest=str(m), drive_dir="")
    assert batch.current_manifest() == str(m) and batch.load_state()["manifest"] == str(m)
    batch.save_run_params(batch.batch_run_params("fast"))
    assert batch.load_run_params()["sampling_steps"] == 50


def test_result_card_and_log_tail(tmp_path, fake_boltz):
    csv = write_csv(tmp_path / "in.csv", [
        {"job_name": "ok1", "protein_sequence": "MKTAYIAK", "ligand_smiles": "c1ccccc1O", "binder": "B", "affinity": "true"},
        {"job_name": "boom", "protein_sequence": "MKTFAILMEAK"},
    ])
    m = str(batch.build_manifest_auto(csv))
    batch.run_manifest(m, batch.batch_run_params("fast"), verbose=False)
    name, html = batch.job_result_html(m)                                      # no name: the best job
    assert name == "ok1" and "bz-res" in html and ("ATOM" in html or "data_" in html)
    with pytest.raises(batch.SpecError, match="status FAILED"):
        batch.job_result_html(m, "boom")
    with pytest.raises(batch.SpecError, match="No job called 'zzz'"):
        batch.job_result_html(m, "zzz")
    tail = batch.log_tail(m, "boom", lines=5)
    assert tail and len(tail.splitlines()) <= 5 and "%|" not in tail


def test_upload_category_and_stop_message():
    assert [batch.upload_category(n) for n in ("a.CSV", "b.fasta", "t.pdb", "t.cif", "m.a3m", "j.yml", "x.zip", "y.txt")] == \
        ["tables", "tables", "templates", "templates", "msas", "yamls", "uploads", "uploads"]
    assert batch.Stop("fix it")._render_traceback_() == ["\x1b[1;31m[✘] fix it\x1b[0m"]


def test_jobs_sharing_a_protein_ask_the_msa_server_once(tmp_path, fake_boltz, monkeypatch):
    monkeypatch.delenv("BOLTZ2NB_MSA_CACHE", raising=False)
    csv = write_csv(tmp_path / "in.csv", [
        {"job_name": "lig1", "protein_sequence": "MKTAYIAKQR", "ligand_smiles": "c1ccccc1O", "binder": "B"},
        {"job_name": "lig2", "protein_sequence": "MKTAYIAKQR", "ligand_smiles": "CCO", "binder": "B"},
        {"job_name": "single", "protein_sequence": "MKTAYIAKQR", "msa_mode": "none"},
    ])
    m = batch.build_manifest_auto(csv)
    res = batch.run_manifest(str(m), batch.batch_run_params("fast"), verbose=False)
    assert set(res["status"]) == {"COMPLETED"}
    cmds = {r.job_name: batch.read_json(Path(r.job_dir) / "run_context.json")["command"] for r in res.itertuples()}
    assert "--use_msa_server" in cmds["lig1"] and "--use_msa_server" not in cmds["lig2"], cmds
    assert "--use_msa_server" not in cmds["single"]
    assert "msa:" in Path(res.loc[1, "yaml_path"]).read_text() and list((batch.WORK_ROOT / "msa_cache").glob("*.csv"))
    off = batch.build_manifest_auto(write_csv(tmp_path / "b.csv", [{"job_name": "lig3", "protein_sequence": "MKTAYIAKQR"}]), "b")
    r3 = batch.run_manifest(str(off), dict(batch.batch_run_params("fast"), reuse_msas=False), verbose=False)
    assert "--use_msa_server" in batch.read_json(Path(r3.loc[0, "job_dir"]) / "run_context.json")["command"]
