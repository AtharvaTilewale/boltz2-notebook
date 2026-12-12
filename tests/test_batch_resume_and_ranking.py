"""Batch: cyclic and seed columns, replicates and the ranking built on them, results kept on rebuild, progress saved to and restored from Drive."""
import sys
from pathlib import Path

import pandas as pd
import pytest

from boltz2nb import batch

SEQ = "MKTAYIAKQRQISFVKSHFSRQ"


@pytest.fixture(autouse=True)
def work_root(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHON_FOR_FAKE", sys.executable)
    batch.set_work_root(tmp_path / "boltz_batch")
    batch.ensure_workspace()
    return batch.WORK_ROOT


def write_csv(path: Path, rows):
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def manifest_of(path):
    return pd.read_csv(path, dtype=str).fillna("").set_index("job_name")


def command_of(job_dir):
    return batch.read_json(Path(job_dir) / "run_context.json")["command"]


# ------------------------------------------------------------------ cyclic and seed columns
def test_cyclic_column_marks_all_protein_chains_or_the_named_ones(tmp_path):
    m = batch.build_manifest_from_csv(str(write_csv(tmp_path / "c.csv", [
        {"job_name": "all", "protein_sequence": "CYKLPGSC:CAKLPGSC", "cyclic": "true", "msa_mode": "none"},
        {"job_name": "one", "protein_sequence": "CYKLPGSC:CAKLPGSC", "cyclic": "B", "msa_mode": "none"},
        {"job_name": "none", "protein_sequence": "CYKLPGSC", "cyclic": "false", "msa_mode": "none"},
        {"job_name": "wrong", "protein_sequence": "CYKLPGSC", "cyclic": "C", "msa_mode": "none"}])))
    df = manifest_of(m)
    text = {j: Path(df.loc[j, "yaml_path"]).read_text() for j in ("all", "one", "none")}
    assert text["all"].count("cyclic: true") == 2 and text["one"].count("cyclic: true") == 1 and "cyclic" not in text["none"]
    assert "not protein chains" in df.loc["wrong", "validation"]


def test_seed_column_is_checked_and_reaches_the_command(tmp_path, fake_boltz):
    m = batch.build_manifest_from_csv(str(write_csv(tmp_path / "s.csv", [
        {"job_name": "ok", "protein_sequence": SEQ, "seed": "7"},
        {"job_name": "text", "protein_sequence": SEQ, "seed": "abc"},
        {"job_name": "huge", "protein_sequence": SEQ, "seed": "99999999999"}])))
    df = manifest_of(m)
    assert "not a whole number" in df.loc["text", "validation"] and "outside" in df.loc["huge", "validation"]
    res = batch.run_manifest(str(m), batch.batch_run_params("fast", seed=3), verbose=False).set_index("job_name")
    cmd = command_of(res.loc["ok", "job_dir"])
    assert cmd[cmd.index("--seed") + 1] == "7"                         # the job's own seed beats the run's
    assert res.loc["text", "status"] == "FAILED" and res.loc["huge", "status"] == "FAILED"


# ------------------------------------------------------------------ replicates
def test_replicates_repeat_each_job_with_different_seeds(tmp_path, fake_boltz):
    csv = write_csv(tmp_path / "r.csv", [{"job_name": "a", "protein_sequence": SEQ, "ligand_smiles": "CCO", "binder": "B"},
                                         {"job_name": "b", "protein_sequence": SEQ, "ligand_smiles": "CCN", "binder": "B", "seed": "10"}])
    m = batch.build_manifest_auto(csv, replicates=3)
    df = manifest_of(m)
    assert list(df.index) == ["a", "a_seed1", "a_seed2", "b", "b_seed11", "b_seed12"]
    assert df["seed"].tolist() == ["0", "1", "2", "10", "11", "12"] and set(df["replicate_of"][:3]) == {"a"}
    res = batch.run_manifest(str(m), batch.batch_run_params("fast"), verbose=False)
    assert set(res["status"]) == {"COMPLETED"}
    cmd = command_of(res.set_index("job_name").loc["a_seed2", "job_dir"])
    assert cmd[cmd.index("--seed") + 1] == "2"
    ranked = batch.rank_results(batch.summarize_manifest(str(m)), top_n=10, metric="affinity_probability_binary")
    assert sorted(ranked["job_name"]) == ["a", "b"] and ranked["n_runs"].tolist() == [3, 3]
    assert ranked["spread"].notna().all()
    name, _html = batch.job_result_html(str(m), "")                    # the card is of a real run, not of the group name
    assert name in df.index


def summary_frame(rows):
    base = {"status": "COMPLETED", "target": "", "replicate_of": "", "affinity_member_spread": 0.0}
    return pd.DataFrame([{**base, **r} for r in rows])


def test_rank_in_target_and_percentile():
    s = summary_frame([{"job_name": n, "target": t, "affinity_probability_binary": p} for n, t, p in
                       [("a", "X", .9), ("b", "X", .5), ("c", "X", .1), ("d", "Y", .8), ("e", "Y", .2), ("solo", "Z", .6)]])
    r = batch.rank_results(s, top_n=10, metric="affinity_probability_binary").set_index("job_name")
    assert list(r.index) == ["a", "d", "solo", "b", "e", "c"]
    assert r["rank_in_target"].to_dict() == {"a": 1, "b": 2, "c": 3, "d": 1, "e": 2, "solo": 1}
    assert r.loc["a", "percentile_in_target"] == 100 and r.loc["b", "percentile_in_target"] == 50 and r.loc["c", "percentile_in_target"] == 0
    assert r.loc["d", "percentile_in_target"] == 100 and r.loc["e", "percentile_in_target"] == 0
    assert pd.isna(r.loc["solo", "percentile_in_target"])              # a target of one job has nothing to be compared with


def test_a_lower_is_better_metric_ranks_the_lowest_first_within_a_target():
    s = summary_frame([{"job_name": n, "target": "X", "affinity_pred_value": v} for n, v in [("a", -1.0), ("b", 0.5), ("c", 2.0)]])
    r = batch.rank_results(s, metric="affinity_pred_value").set_index("job_name")
    assert list(r.index) == ["a", "b", "c"] and r.loc["a", "percentile_in_target"] == 100 and r.loc["c", "percentile_in_target"] == 0


def test_replicates_become_a_mean_with_a_spread_and_close_jobs_are_called_tied():
    s = summary_frame([{"job_name": "p", "replicate_of": "p", "affinity_probability_binary": .8},
                       {"job_name": "p_seed1", "replicate_of": "p", "affinity_probability_binary": .6},
                       {"job_name": "p_seed2", "replicate_of": "p", "affinity_probability_binary": .7},
                       {"job_name": "q", "replicate_of": "q", "affinity_probability_binary": .64},
                       {"job_name": "q_seed1", "replicate_of": "q", "affinity_probability_binary": .66}])
    r = batch.rank_results(s, metric="affinity_probability_binary").set_index("job_name")
    assert list(r.index) == ["p", "q"] and r.loc["p", "n_runs"] == 3
    assert r.loc["p", "affinity_probability_binary"] == pytest.approx(0.7) and r.loc["p", "spread"] == pytest.approx(0.2)
    assert r.loc["p", "best_run"] == "p"
    notes = batch.ranking_notes(r.reset_index(), "affinity_probability_binary")
    assert any("tied" in n for n in notes) and not any("run once" in n for n in notes)


def test_notes_say_what_the_metric_is_and_when_targets_are_mixed_or_runs_single():
    s = summary_frame([{"job_name": "a", "target": "X", "affinity_probability_binary": .9, "affinity_member_spread": 1.4},
                       {"job_name": "b", "target": "Y", "affinity_probability_binary": .5}])
    r = batch.rank_results(s, metric="affinity_probability_binary")
    text = " ".join(batch.ranking_notes(r, "affinity_probability_binary"))
    assert "not a measured affinity" in text and "2 different targets" in text and "run once" in text and "10-fold" in text
    assert "only meaningful for ordering related compounds" in " ".join(batch.ranking_notes(r, "affinity_pred_value"))
    assert batch.ranking_notes(r.head(0), "iptm") == []


# ------------------------------------------------------------------ finished jobs are kept, and a changed setting is reported
def test_a_finished_job_survives_loading_the_same_input_again_but_not_a_changed_one(tmp_path, fake_boltz):
    rows = [{"job_name": "a", "protein_sequence": SEQ}, {"job_name": "b", "protein_sequence": SEQ[:15]}]
    csv = write_csv(tmp_path / "k.csv", rows)
    m = batch.build_manifest_auto(csv)
    batch.run_manifest(str(m), batch.batch_run_params("fast"), verbose=False)
    m = batch.build_manifest_auto(csv)                                   # Step 2 run again
    assert manifest_of(m)["status"].tolist() == ["COMPLETED", "COMPLETED"]
    assert batch.summarize_manifest(str(m))["model_path"].notna().all()
    write_csv(tmp_path / "k.csv", [rows[0], {"job_name": "b", "protein_sequence": SEQ[:16]}])      # b's protein changed
    m = batch.build_manifest_auto(csv)
    assert manifest_of(m)["status"].tolist() == ["COMPLETED", "PENDING"]


def test_a_changed_seed_does_not_keep_the_result_of_the_old_seed(tmp_path, fake_boltz):
    csv = write_csv(tmp_path / "k.csv", [{"job_name": "a", "protein_sequence": SEQ, "seed": "1"}])
    m = batch.build_manifest_auto(csv)
    batch.run_manifest(str(m), batch.batch_run_params("fast"), verbose=False)
    assert manifest_of(batch.build_manifest_auto(csv))["status"].tolist() == ["COMPLETED"]        # same seed: kept
    write_csv(tmp_path / "k.csv", [{"job_name": "a", "protein_sequence": SEQ, "seed": "2"}])        # same YAML, other seed
    out = batch.WORK_ROOT / "jobs" / "job_a" / "output"
    assert out.exists()                                                                         # the old seed's prediction is still there ...
    df = manifest_of(batch.build_manifest_auto(csv))
    assert df["status"].tolist() == ["PENDING"] and df["seed"].astype(str).tolist() == ["2"]
    assert not out.exists()                                                                     # ... and is cleared: Boltz would reuse it without --override


def test_a_changed_protein_does_not_leave_the_old_prediction_to_be_reused(tmp_path, fake_boltz):
    csv = write_csv(tmp_path / "k.csv", [{"job_name": "a", "protein_sequence": SEQ}])
    batch.run_manifest(str(batch.build_manifest_auto(csv)), batch.batch_run_params("fast"), verbose=False)
    out = batch.WORK_ROOT / "jobs" / "job_a" / "output"
    assert out.exists()
    write_csv(tmp_path / "k.csv", [{"job_name": "a", "protein_sequence": SEQ[:16]}])
    batch.build_manifest_auto(csv)
    assert not out.exists()


def test_a_seed_that_is_not_a_whole_number_is_refused_not_rounded(tmp_path):
    rows = [{"job_name": "frac", "protein_sequence": SEQ, "seed": "1.5"},
            {"job_name": "text", "protein_sequence": SEQ, "seed": "abc"},
            {"job_name": "float_ok", "protein_sequence": SEQ, "seed": "5.0"}]       # a CSV column with gaps is read as floats
    for n in (1, 3):
        df = manifest_of(batch.build_manifest_from_csv(str(write_csv(tmp_path / f"f{n}.csv", rows)), manifest_name=f"m{n}", replicates=n))
        assert "not a whole number" in df.loc["frac", "validation"] and "not a whole number" in df.loc["text", "validation"]
        assert df["validation"].fillna("").loc["float_ok"] == ""
    assert list(df.index) == ["frac", "text", "float_ok", "float_ok_seed6", "float_ok_seed7"]      # the bad ones are not repeated
    assert df["seed"].astype(str).loc["float_ok_seed7"] == "7"


def test_finished_jobs_made_with_other_settings_are_reported_and_can_be_run_again(tmp_path, fake_boltz, capsys):
    m = batch.build_manifest_auto(write_csv(tmp_path / "k.csv", [{"job_name": "a", "protein_sequence": SEQ}]))
    batch.run_manifest(str(m), batch.batch_run_params("fast"), verbose=False)
    capsys.readouterr()
    batch.run_manifest(str(m), batch.batch_run_params("balanced"), verbose=True)
    out = capsys.readouterr().out
    assert "1 finished job(s) were run with other settings" in out and "0 to run" in out
    res = batch.run_manifest(str(m), batch.batch_run_params("balanced", skip_completed=False), verbose=True)
    assert "1 to run" in capsys.readouterr().out
    cmd = command_of(res.loc[0, "job_dir"])
    assert "--override" in cmd


# ------------------------------------------------------------------ Drive
@pytest.fixture
def drive(tmp_path, monkeypatch):
    root = tmp_path / "drive" / "MyDrive"
    root.mkdir(parents=True)
    monkeypatch.setenv("BOLTZ2NB_DRIVE_ROOT", str(root))
    return root


def test_progress_is_saved_to_drive_and_comes_back_in_a_new_runtime(tmp_path, fake_boltz, drive, capsys):
    csv = write_csv(tmp_path / "d.csv", [{"job_name": "a", "protein_sequence": SEQ}, {"job_name": "b", "protein_sequence": SEQ[:15]},
                                         {"job_name": "boom", "protein_sequence": "MKTFAILMEAK"}])
    assert batch.drive_dir() is None
    dest = batch.enable_drive_sync("My project/../x")                     # the folder name cannot leave MyDrive
    assert dest.parent.parent == drive and dest.name == "workspace" and batch.drive_dir() == dest
    m = batch.build_manifest_auto(csv)
    batch.save_state(manifest=str(m))
    (batch.WORK_ROOT / "jobs" / "job_a" / "output" / "boltz_results_a" / "processed").mkdir(parents=True)
    (batch.WORK_ROOT / "jobs" / "job_a" / "output" / "boltz_results_a" / "processed" / "big.npz").write_bytes(b"x")
    batch.run_manifest(str(m), batch.batch_run_params("fast"), verbose=True)
    assert "Progress saved to Google Drive" in capsys.readouterr().out
    assert (dest / "jobs" / "job_a" / "status.json").is_file() and (dest / "jobs" / "job_b" / "status.json").is_file()
    assert (dest / "manifests" / "batch_manifest.csv").is_file() and (dest / "workspace_state.json").is_file()
    assert not list(dest.rglob("processed")), "Boltz's preprocessing folder is not progress"

    first_root = batch.WORK_ROOT                                          # the runtime is replaced: a new, empty workspace
    batch.set_work_root(tmp_path / "second_runtime" / "boltz_batch")
    batch.ensure_workspace()
    assert batch.drive_dir() is None
    batch.enable_drive_sync("My project/../x")
    back = batch.restore_from_drive()
    assert back["finished_on_drive"] == 2 and back["restored"] == 2 and back["manifest"].startswith(str(batch.WORK_ROOT))
    assert batch.current_manifest() == back["manifest"] and str(first_root) not in Path(back["manifest"]).read_text()
    assert batch.read_json(batch.WORK_ROOT / "jobs" / "job_a" / "status.json")["status"] == "COMPLETED"
    m2 = batch.build_manifest_auto(csv)                                  # Step 2 again with the same file
    capsys.readouterr()
    res = batch.run_manifest(str(m2), batch.batch_run_params("fast"), verbose=True)
    assert "1 to run" in capsys.readouterr().out                         # only the job that had not finished
    status = dict(zip(res["job_name"], res["status"]))
    assert status["a"] == "COMPLETED" and status["b"] == "COMPLETED"
    assert batch.summarize_manifest(str(m2)).set_index("job_name").loc["a", "model_path"].startswith(str(batch.WORK_ROOT))


def test_restoring_needs_drive_to_be_on_and_resets_a_job_the_dead_runtime_was_running(tmp_path, drive):
    with pytest.raises(batch.SpecError, match="not switched on"):
        batch.restore_from_drive()
    batch.enable_drive_sync("p")
    job = batch.WORK_ROOT / "jobs" / "job_x"
    job.mkdir(parents=True)
    batch.write_json(job / "status.json", {"status": "RUNNING"})
    batch.restore_from_drive()
    assert batch.read_json(job / "status.json")["status"] == "PENDING"


def test_a_job_that_was_not_fully_copied_is_not_taken_for_finished(tmp_path, drive):
    dest = batch.enable_drive_sync("p")
    half = dest / "jobs" / "job_half"
    (half / "output").mkdir(parents=True)
    (half / "output" / "partial.pdb").write_text("ATOM")                  # no status.json yet: the copy was cut short
    done = dest / "jobs" / "job_done"
    done.mkdir(parents=True)
    batch.write_json(done / "status.json", {"status": "COMPLETED"})
    back = batch.restore_from_drive()
    assert back["finished_on_drive"] == 1 and (batch.WORK_ROOT / "jobs" / "job_done").is_dir()
    assert not (batch.WORK_ROOT / "jobs" / "job_half").exists()


def test_a_failing_drive_never_stops_the_run(tmp_path, fake_boltz, drive, monkeypatch, capsys):
    batch.enable_drive_sync("p")
    m = batch.build_manifest_auto(write_csv(tmp_path / "f.csv", [{"job_name": "a", "protein_sequence": SEQ}]))

    def full(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(batch, "_copy_job", full)
    res = batch.run_manifest(str(m), batch.batch_run_params("fast"), verbose=True)
    out = capsys.readouterr().out
    assert res.loc[0, "status"] == "COMPLETED" and "Could not save to Drive" in out and "No space left" in out
    assert batch.sync_to_drive("a").startswith("OSError")


def test_drive_outside_colab_is_explained(tmp_path, monkeypatch):
    monkeypatch.setenv("BOLTZ2NB_DRIVE_ROOT", str(tmp_path / "content" / "drive" / "MyDrive"))
    monkeypatch.setitem(sys.modules, "google", None)
    with pytest.raises(batch.SpecError, match="only be used in Google Colab"):
        batch.mount_drive()


def test_resuming_brings_back_the_input_of_jobs_that_still_have_to_run(tmp_path, fake_boltz, drive):
    csv = write_csv(tmp_path / "d.csv", [{"job_name": "a", "protein_sequence": SEQ}, {"job_name": "b", "protein_sequence": SEQ[:15]}])
    batch.enable_drive_sync("p")
    m = batch.build_manifest_auto(csv)
    batch.save_state(manifest=str(m))
    batch.run_manifest(str(m), batch.batch_run_params("fast"), max_jobs=1, verbose=False)       # b is left
    batch.set_work_root(tmp_path / "next" / "boltz_batch")
    batch.ensure_workspace()
    batch.enable_drive_sync("p")
    back = batch.restore_from_drive()                                       # Step 2 "resume": no new input is given
    res = batch.run_manifest(back["manifest"], batch.batch_run_params("fast"), verbose=False)
    assert dict(zip(res["job_name"], res["status"])) == {"a": "COMPLETED", "b": "COMPLETED"}
