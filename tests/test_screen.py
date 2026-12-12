"""Ligand screening: reading the target and the molecules, checking them, the job list, and the ranking with its control."""
import sys

import pandas as pd
import pytest

from boltz2nb import batch, screen

SEQ = "MKTAYIAKQRQISFVKSHFSRQ"


@pytest.fixture(autouse=True)
def work_root(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHON_FOR_FAKE", sys.executable)
    batch.set_work_root(tmp_path / "boltz_screen")
    batch.ensure_workspace()
    return batch.WORK_ROOT


# ------------------------------------------------------------------ target
def test_the_example_target_is_the_260_residue_enzyme():
    info = screen.check_target(screen.EXAMPLE_TARGET)
    assert info["residues"] == 260 and len(info["chains"]) == 1 and not info["problems"]


@pytest.mark.parametrize("text,chains", [
    (">p1 name\nMKTAYIAK\nQRQISF\n>p2\nGGGGSGGGGS", ["MKTAYIAKQRQISF", "GGGGSGGGGS"]),
    ("mkt ayiak : qrqisfvk", ["MKTAYIAK", "QRQISFVK"]),
    ("MKTAYIAK\nQRQISFVK", ["MKTAYIAK", "QRQISFVK"]),
])
def test_target_text_forms(text, chains):
    assert screen.parse_target(text) == chains


def test_target_problems_and_warnings():
    assert "Paste the protein sequence" in screen.check_target("")["problems"][0]
    assert "not amino acids" in screen.check_target("MKT1AYIAKQRQISFVKSHFSRQ")["problems"][0]
    assert not screen.check_target("MKTAYIAK")["problems"] and "only 8 residues" in screen.check_target("MKTAYIAK")["warnings"][0]
    assert "more than 20 chains" in screen.check_target(":".join([SEQ] * 21))["problems"][0]


# ------------------------------------------------------------------ molecules
def test_molecule_text_forms():
    table = "smiles,name\nCCO,ethanol\nCCN,ethylamine\n"
    assert screen.parse_compounds(table) == [{"name": "ethanol", "smiles": "CCO"}, {"name": "ethylamine", "smiles": "CCN"}]
    assert screen.parse_compounds("name;smiles\nethanol;CCO") == [{"name": "ethanol", "smiles": "CCO"}]
    assert screen.parse_compounds("smiles\tid\nCCO\tm1") == [{"name": "m1", "smiles": "CCO"}]
    assert screen.parse_compounds("SMILES\nCCO\nCCN") == [{"name": "", "smiles": "CCO"}, {"name": "", "smiles": "CCN"}]
    assert screen.parse_compounds("# a comment\n\nCCO ethanol\nethylamine CCN\nC1CCCCC1") == [
        {"name": "ethanol", "smiles": "CCO"}, {"name": "ethylamine", "smiles": "CCN"}, {"name": "", "smiles": "C1CCCCC1"}]
    assert screen.parse_compounds("d C1CC") == [{"name": "d", "smiles": "C1CC"}]
    assert screen.parse_compounds("") == []


def test_molecules_are_checked_and_the_reason_is_given():
    parsed = screen.parse_compounds("""
        aspirin CC(=O)Oc1ccccc1C(=O)O
        aspirin_again CC(=O)Oc1ccccc1C(=O)O
        broken C1CC(
        salt [Na+].CC(=O)[O-]
        huge C""" + "C" * 140 + """
        aspirin CCO""")
    t = screen.check_compounds(parsed).set_index("name")
    assert list(t.index) == ["aspirin", "aspirin_again", "broken", "salt", "huge", "aspirin_2"]       # names stay unique
    assert t["include"].to_dict() == {"aspirin": True, "aspirin_again": False, "broken": False, "salt": True, "huge": False, "aspirin_2": True}
    assert "same molecule as aspirin" in t.loc["aspirin_again", "note"]
    assert not t.loc["broken", "valid"]
    assert "salt or counter-ion removed" in t.loc["salt", "note"] and t.loc["salt", "smiles"] == "CC(=O)[O-]"
    assert "more than the 128" in t.loc["huge", "note"] and t.loc["aspirin", "heavy_atoms"] == 13
    kept = screen.check_compounds(parsed[3:4], keep_largest_fragment=False)
    assert "removed" not in kept.loc[0, "note"] and kept.loc[0, "smiles"] == "[Na+].CC(=O)[O-]" and "several fragments" in kept.loc[0, "note"]


def test_a_large_molecule_runs_with_a_warning_above_the_trained_size():
    big = "C" * 60
    t = screen.check_compounds([{"name": "big", "smiles": big}])
    assert t.loc[0, "include"] and "above the 56" in t.loc[0, "note"]


def test_molecule_cards_mark_what_will_not_run():
    t = screen.check_compounds(screen.parse_compounds("ok CCO\nbad C1CC("))
    page = screen.compounds_html(t)
    assert "ok" in page and "bad" in page and "#c0392b" in page and "<svg" in page


def test_checked_molecules_are_remembered_for_the_next_step():
    t = screen.check_compounds(screen.parse_compounds("ok CCO"))
    screen.save_checked(t, "tgt", ["MKTAYIAK"])
    name, chains, back = screen.load_checked()
    assert name == "tgt" and chains == ["MKTAYIAK"] and back["include"].tolist() == [True]


def test_loading_before_the_steps_say_which_step_is_missing():
    with pytest.raises(screen.SpecError, match="Step 2"):
        screen.load_checked()
    batch.save_state(screen_chains=["MKTAYIAK"])
    with pytest.raises(screen.SpecError, match="Step 3"):
        screen.load_checked()


# ------------------------------------------------------------------ job list
def make_table(*pairs):
    return screen.check_compounds([{"name": n, "smiles": s} for n, s in pairs])


def test_the_job_list_has_the_control_first_and_affinity_on_for_each():
    path = screen.write_screen_csv("my target", [SEQ, SEQ[:10]], make_table(("a", "CCO"), ("b", "CCN"), ("c", "CCC")),
                                   control=("known drug", "CC(=O)Nc1nnc(s1)S(N)(=O)=O"), max_compounds=2)
    df = pd.read_csv(path, dtype=str).fillna("")
    assert df["job_name"].tolist() == ["control_known_drug", "a", "b"]
    assert set(df["binder"]) == {"C"} and set(df["affinity"]) == {"true"} and df.loc[0, "protein_sequence"] == f"{SEQ}:{SEQ[:10]}"
    assert path.name == "screen_my_target.csv"


def test_the_job_list_refuses_when_nothing_can_run():
    with pytest.raises(screen.SpecError, match="No molecule can be run"):
        screen.write_screen_csv("t", [SEQ], screen.check_compounds([{"name": "bad", "smiles": "C1CC("}]))
    with pytest.raises(screen.SpecError, match="No target sequence"):
        screen.write_screen_csv("t", [], make_table(("a", "CCO")))


# ------------------------------------------------------------------ run and rank
def run_screen(tmp_path, names, **kw):
    table = make_table(*[(n, s) for n, s in names])
    csv = screen.write_screen_csv("t", [SEQ], table, control=kw.pop("control", None))
    manifest = batch.build_manifest_auto(csv, replicates=kw.pop("replicates", 1))
    batch.run_manifest(str(manifest), batch.batch_run_params("fast"), verbose=False)
    return str(manifest)


def test_a_finished_screen_is_ranked_with_the_control_marked(tmp_path, fake_boltz):
    manifest = run_screen(tmp_path, [("a", "CCO"), ("b", "CCN")], control=("known", "CCCO"))
    ranked, notes = screen.screen_results(manifest)
    assert set(ranked["job_name"]) == {"control_known", "a", "b"} and ranked["rank"].tolist() == [1, 2, 3]
    assert ranked["is_control"].sum() == 1 and set(ranked["smiles"]) == {"CCO", "CCN", "CCCO"}
    assert any("not a measured affinity" in n for n in notes)
    assert screen.control_summary(ranked).startswith("The control known ranked rank")
    page = screen.screen_table_html(ranked)
    assert page.count("<tr>") == 4 and "control_known" in page and "<svg" in page
    out = screen.save_results_csv(ranked)
    assert out.is_file() and pd.read_csv(out)["rank"].tolist() == [1, 2, 3]
    assert "3 done" in screen.timing_text(manifest) and "0 left" in screen.timing_text(manifest)


def test_the_control_verdict_depends_on_where_it_landed():
    ranked = pd.DataFrame({"job_name": ["x", "y", "z", "control_k"], "rank": [1, 2, 3, 4], "is_control": [False, False, False, True],
                           "percentile_in_target": [100.0, 67.0, 33.0, 0.0]})
    assert "did not rank near the top" in screen.control_summary(ranked)
    ranked = pd.DataFrame({"job_name": ["control_k", "y", "z"], "rank": [1, 2, 3], "is_control": [True, False, False],
                           "percentile_in_target": [100.0, 50.0, 0.0]})
    assert "top third" in screen.control_summary(ranked)
    assert screen.control_summary(ranked.assign(is_control=False)) == ""


def test_replicates_in_a_screen_show_their_spread(tmp_path, fake_boltz):
    manifest = run_screen(tmp_path, [("a", "CCO"), ("b", "CCN")], replicates=2)
    ranked, notes = screen.screen_results(manifest)
    assert sorted(ranked["job_name"]) == ["a", "b"] and ranked["n_runs"].tolist() == [2, 2]
    assert "over 2 runs" in screen.screen_table_html(ranked)
    assert not any("run once" in n for n in notes)


def test_nothing_finished_means_an_empty_ranking_not_an_error(tmp_path):
    csv = screen.write_screen_csv("t", [SEQ], make_table(("a", "CCO")))
    manifest = batch.build_manifest_auto(csv)
    ranked, notes = screen.screen_results(str(manifest))
    assert ranked.empty and notes == []
    assert "1 molecule(s) to run" in screen.timing_text(str(manifest))
