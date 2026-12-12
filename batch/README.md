# Boltz2 Batch notebook

Run **many Boltz-2 predictions in one go** on a free Colab GPU: list your jobs in one file, run them all, then rank and inspect the results.

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/AtharvaTilewale/boltz2-notebook/blob/main/batch/Boltz2_Batch_v1_beta.ipynb)
![Experimental](https://img.shields.io/badge/Pre--release-Experimental-orange)

For a single prediction, use the [main notebook](../README.md): it has a guided input form and a full report. To rank many molecules against one protein, the [Ligand screen notebook](../screen/README.md) takes just the target and a list of molecules.

## Quick start

1. Open the notebook and choose **Runtime → Change runtime type → T4 GPU** (or better) → **Save**.
2. **Step 1 · Set up Boltz-2**: installs everything (about 2 minutes, once per session).
3. **Step 2 · Add your jobs**: upload your job file, or pick `example` to try three small jobs.
4. **Step 3 · Choose settings and check the jobs**: pick a run profile; jobs with problems are listed before anything runs.
5. **Step 4 · Run the jobs**: runs them one after another.
6. **Step 5 · Rank the results**, **Step 6 · Look at one job** (scores and the 3-D structure), **Step 7 · Why did a job fail?**, **Step 8 · Download or save the results**.

## The job file

### CSV (recommended)

One row per job. Only `job_name` and `protein_sequence` are required.

```csv
job_name,protein_sequence,ligand_smiles,binder
apo_kinase,MKTAYIAKQRQISFVKSHFSRQLEERLGL,,
kinase_aspirin,MKTAYIAKQRQISFVKSHFSRQLEERLGL,CC(=O)Oc1ccccc1C(=O)O,B
dimer,MKTAYIAKQRQISF:MKTAYIAKQRQISF,,
```

| Column | What it is | Example |
|---|---|---|
| `job_name` | Unique name; becomes the folder and file names | `kinase_aspirin` |
| `protein_sequence` | Protein chain(s) in one-letter code; separate chains with `:` | `MKTAYIAK:MKTAYIAK` |
| `ligand_smiles` | Small molecule as SMILES | `CC(=O)Oc1ccccc1C(=O)O` |
| `ligand_ccd` | Small molecule as a PDB chemical component code (instead of SMILES) | `ATP` |
| `binder` | Chain ID to give the ligand; setting it also turns on binding-affinity prediction | `B` |
| `affinity` | `true` or `false`: predict binding affinity for the ligand (default: `true` when `binder` is set) | `true` |
| `dna_sequence`, `rna_sequence` | DNA or RNA chain(s), `:`-separated | `ACGTACGT` |
| `msa_mode` | `server` (ColabFold MSA, default; jobs with the same protein share one server MSA) or `none` (single sequence, faster but less accurate) | `none` |
| `msa_path` | Your own `.a3m` alignment for the protein | `my_target.a3m` |
| `template_file`, `template_chain_id` | A structure template (`.pdb` or `.cif`) and the chain to use | `parent.cif`, `A` |
| `cyclic` | Make protein chains cyclic: `true` for every protein chain, or chain letters such as `B` | `true` |
| `seed` | Random seed of this job (a whole number from 0 to 4294967295); it overrides the run's seed | `7` |
| `notes` | Anything; kept in the job list | `series 2` |

Files named in `msa_path` or `template_file` can be uploaded in Step 2 together with the CSV; a bare file name is enough.

### FASTA

Proteins only. The text after `>` is the job name; separate the chains of a complex with `:`.

```fasta
>target_A
MKTAYIAKQRQISFVKSHFSRQLEERLGL
>heterodimer
MKTAYIAKQRQISF:SHFSRQLEERLGLIEV
```

### ZIP of YAML files

One [Boltz YAML file](https://github.com/jwohlwend/boltz/blob/main/docs/prediction.md) per job, for everything the CSV can't express (constraints, modifications, several ligands). The file name is the job name.

## Repeating jobs with different seeds (REPLICATES)

Boltz-2 predictions change with the random seed, and so does the order of a ranking. Set `REPLICATES` in Step 2 to run every job that many times (1, 2, 3 or 5); the copies are called `name_seed1`, `name_seed2`, … and count from the job's own `seed`. Step 5 then shows one row per job: the **mean** of the metric, the **spread** between the runs (highest minus lowest) and `n_runs`. Two neighbouring jobs that differ by less than their spread are reported as tied. Replicates cost that many times the GPU time.

## Progress on Google Drive

A Colab session ends after about 90 minutes without activity (12 hours at most on the free plan) and its disk is wiped. Tick `KEEP_PROGRESS_ON_DRIVE` in Step 1 to copy every finished job to `MyDrive/<DRIVE_FOLDER>/workspace` as soon as it ends; the first time, Colab asks for Drive access. After a disconnect: run Step 1 with the same folder name (it brings the finished jobs back), run Step 2 with `INPUT = resume` (or load the same file again), run Step 3, then Step 4, which runs only what is left. A job that was running when the session ended runs again. Finished jobs made with other settings are kept; tick `RERUN_COMPLETED` in Step 4 to run them again. Boltz's preprocessing folders are not copied: they are large and not results.

## Run profiles

| Profile | Recycling steps | Sampling steps | Samples | Other | Use it for |
|---|---|---|---|---|---|
| `fast` | 2 | 50 | 1 | MSA depth 256 | Checking that a screen runs |
| `balanced` | 3 | 200 | 1 | | Most screens (default) |
| `scientific` | 5 | 200 | 5 | physical potentials | Final runs; about 5x slower |
| `custom` | your values | your values | your values | | Anything else |

## Ranking metrics (Step 5)

| Metric | Meaning | Better |
|---|---|---|
| `affinity_probability_binary` | Probability that the ligand binds (0–1) | higher |
| `affinity_pred_value` | Predicted log10 IC50 in µM (−2 ≈ 10 nM, 0 = 1 µM) | lower |
| `confidence_score` | Overall confidence (0.8 × pLDDT + 0.2 × ipTM) | higher |
| `iptm` | Confidence in the chain–chain interfaces | higher |
| `complex_plddt` | Mean per-residue confidence | higher |
| `ptm` | Confidence in the overall fold | higher |
| `min_interface_pae` | Lowest mean inter-chain PAE, in Å | lower |

`auto` uses the binding probability when any job has a ligand, else ipTM, else the confidence score. Use the binding probability to separate binders from decoys and the IC50 only to rank close analogues; the affinity module is trained on small molecules.

### Reading the ranking

- **Compare jobs of one target.** Affinity values are not comparable between different proteins. When the jobs have several targets, Step 5 adds `percentile_in_target` (100 = best of the jobs that share its protein) and says so.
- **One run is a sample.** Use `REPLICATES` and read the spread before trusting a close order.
- **Ensemble disagreement.** When the two affinity models differ by 10-fold or more, the value is flagged as uncertain.
- **Limits of the affinity module.** Boltz-2 affinity is for small-molecule ligands (up to 128 heavy atoms; it was trained on molecules up to about 56) bound to a protein. A larger ligand stops Boltz, so the notebook refuses it in Step 2 (or, when the affinity was only implied by `binder`, keeps the structure and drops the affinity). Affinity is only for a small-molecule ligand bound to a protein: a job with DNA or RNA is refused when affinity is asked for explicitly, and when it was only implied by `binder` the structure is predicted and the affinity dropped (the job list says so). A job with no protein chain gets a warning.
- **Method and molecular-weight term.** Step 3 (Advanced) can tell Boltz which experiment the structure should resemble (`METHOD`) and switch on its optional molecular-weight correction of the affinity value (`AFFINITY_MW_CORRECTION`). Leave both unset unless you know you need them.

## Where the results are

Everything is under `/content/boltz_batch` while the session runs; Step 8 packs it into one ZIP.

| Path | What it is |
|---|---|
| `jobs/job_<name>/output/` | Boltz output: structures, confidence and affinity JSON, PAE/pLDDT arrays |
| `jobs/job_<name>/status.json` | Status, run time, scores, and the likely cause if it failed |
| `jobs/job_<name>/boltz.log` | The full Boltz log |
| `summaries/batch_results_summary.csv` | All jobs with their scores (Step 5) |
| `summaries/preflight_report.csv` | The checks from Step 3 |
| `summaries/failure_diagnostics.csv` | Failed jobs with likely cause and fix (Step 7) |
| `manifests/*.csv` | The job list and each job's state |

**The workspace lives on the runtime's disk and is deleted when the Colab session ends**, unless you ticked `KEEP_PROGRESS_ON_DRIVE` (see above). Download the ZIP or tick `SAVE_TO_DRIVE` in Step 8 before closing. Completed jobs are skipped, so you can stop Step 4 and run it again to continue.

## When something goes wrong

Step 7 lists the failed jobs with the likely cause and a suggested fix; type a job name there to see the end of its log. Common causes:

| Message | What to do |
|---|---|
| No GPU runtime connected | Runtime → Change runtime type → T4 GPU → Save, then run Step 1 again |
| `invalid characters` in Step 2 | The sequence has letters that are not amino acids (or nucleotides); fix the row |
| GPU ran out of memory | The complex is too large for the GPU: predict fewer chains or a domain, or use an A100 |
| MSA server failed or timed out | The ColabFold server is busy: run Step 4 again later with `RETRY_FAILED`, or set `msa_mode` to `none` |
| Template chain not found | `template_chain_id` must name a chain as Boltz reads the file; `.pdb` files written by Boltz name chains `A1`, `B1`, … |

## Files

```
batch/
├── Boltz2_Batch_v1_beta.ipynb   the notebook
└── README.md                    this guide
boltz2nb/batch.py                the engine (tested in tests/test_batch.py and tests/test_batch_resume_and_ranking.py)
scripts/batch_utils.py           compatibility shim for older copies of the notebook
```

## Version history

- **Unreleased**: Replicates with different seeds (mean and spread in the ranking), progress saved to Google Drive and resumed in a new session, percentile within a target and notes on how far to trust a ranking, `cyclic` and `seed` columns, experimental method and molecular-weight options, affinity limits checked before a job runs. Rebuilt for ease of use: the run profile now applies (it was overwritten by the form values), one input field with upload, example and path, no file paths to type between steps, a result card with the 3-D structure for any job, the end of the log for failed jobs, Drive only when you ask for it; jobs that share a protein reuse one MSA from the server.
- **v2.1.1**: Failure diagnosis no longer blames the MSA server for jobs that use `msa: empty`; inputs the engine skips are reported with its own message.
- **v2.1.0**: Engine moved to `boltz2nb.batch` (tested); multi-chain, DNA/RNA and `affinity` CSV columns; ensemble metrics; `auto` ranking.
- **v1.0.0-beta**: First batch notebook.
