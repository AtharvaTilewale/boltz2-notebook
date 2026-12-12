# Boltz2 Ligand screen notebook

Rank **many small molecules against one protein target** with Boltz-2 on a free Colab GPU. You give the protein sequence and a list of molecules; the notebook predicts each complex with binding affinity, ranks them, and checks the ranking against a molecule that is known to bind.

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/AtharvaTilewale/boltz2-notebook/blob/main/screen/Boltz2_Ligand_Screen.ipynb)
![Experimental](https://img.shields.io/badge/Pre--release-Experimental-orange)

For one prediction use the [main notebook](../README.md); for a table of different jobs (several proteins, DNA/RNA, templates) use the [Batch notebook](../batch/README.md).

## Quick start

1. Open the notebook, choose **Runtime → Change runtime type → T4 GPU** (or better) → **Save**.
2. **Step 1 · Set up Boltz-2** (about 2 minutes, once per session). Tick `KEEP_PROGRESS_ON_DRIVE` to keep finished molecules on Google Drive.
3. **Step 2 · The protein target**: paste the sequence, or tick `USE_EXAMPLE` for human carbonic anhydrase II.
4. **Step 3 · The molecules**: upload a file, type a list, or pick `example`. Each molecule is checked and drawn; the ones that will not run are marked with the reason.
5. **Step 4 · Choose settings**: run profile, an optional control, replicates, and a limit on the number of molecules for a first test.
6. **Step 5 · Run the screen**, **Step 6 · Rank the molecules**, **Step 7 · Look at one molecule**, **Step 8 · Download or save the results**.

Try it first with `USE_EXAMPLE` in Step 2, `example` in Step 3 and the `fast` profile: six small molecules and a control. The first molecule takes longest because the alignment of the target is built once and reused.

## The molecules

Accepted: a table with a `smiles` column (CSV, TSV or `;`-separated, optional `name` or `id` column), or one molecule per line as `SMILES name`, `name SMILES` or just `SMILES`. Lines starting with `#` are ignored. For a salt such as `[Na+].CC(=O)[O-]` only the large part is kept (switch off with `KEEP_LARGEST_FRAGMENT`).

Not run, with the reason shown in Step 3: invalid SMILES, the same molecule twice, and molecules with more than 128 heavy atoms (Boltz-2 affinity stops on them). Molecules above 56 heavy atoms run with a warning, because the affinity module was trained on smaller ones.

## The control

A molecule known to bind the target (`CONTROL_NAME` and `CONTROL_SMILES` in Step 4) is run with the others. Step 6 says where it ranked. If a known binder does not rank near the top, trust the order of the other molecules less for this target. With the example molecules the known binder (acetazolamide) is added for you.

## What this can and cannot tell you

- The ranking uses the **binding probability** of Boltz-2: how likely a molecule is to be a binder. It is not a measured affinity, and the predicted IC50 is only useful to order close analogues.
- The scores come from a model that is good at separating binders from non-binders in a library; it does not replace docking-validated or experimental work for choosing between close candidates.
- Predictions change with the random seed. `REPLICATES` runs every molecule 2, 3 or 5 times; Step 6 then shows the mean and the spread, and treats neighbours closer than the spread as tied.
- Molecules whose two affinity models disagree by 10-fold or more are flagged.
- The target must contain the binding pocket. Give the domain that binds, not a very large protein.
- Use the ranking to choose what to test first.

## Where the results are

Everything is under `/content/boltz_screen` while the session runs: the job list in `manifests/`, each molecule in `jobs/job_<name>/` (structure, scores, log), and the ranking in `summaries/screen_ranking.csv`. Step 8 packs it into one ZIP. As in the Batch notebook, finished molecules are skipped when you run Step 5 again, and with `KEEP_PROGRESS_ON_DRIVE` a new session continues where the old one stopped (run Steps 1 to 4 with the same input, then Step 5).

## Files

```
screen/
├── Boltz2_Ligand_Screen.ipynb   the notebook
└── README.md                    this guide
boltz2nb/screen.py               reading and checking the target and molecules, the ranking (tests/test_screen.py)
boltz2nb/batch.py                the engine shared with the Batch notebook
```
