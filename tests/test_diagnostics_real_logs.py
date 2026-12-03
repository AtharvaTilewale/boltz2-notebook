"""Failure diagnosis against the error messages boltz-community 2.10.12 prints (engine messages only, generic values).

Every log starts with the lines a normal run prints, including the MSA server address: the old rule matched that address and blamed
the MSA server for failures that had other causes (no GPU, killed processes, bad bond atoms, ...).
"""
import pytest

from boltz2nb.diagnostics import NO_GPU_CAUSE, diagnose_failure

PREAMBLE = """MSA server enabled: https://api.colabfold.com
MSA server authentication: no credentials provided
Checking input data.
Processing 1 inputs with 1 threads.
Calling MSA server for target job with 1 sequences
MSA server URL: https://api.colabfold.com
MSA pairing strategy: greedy
Running structure prediction for 1 input.
"""

ERRORS = {
    "no_gpu": ('    raise MisconfigurationException("No supported gpu backend found!")\n'
               "lightning_fabric.utilities.exceptions.MisconfigurationException: No supported gpu backend found!"),
    "prediction_failed": ("| WARNING: ran out of memory, skipping batch\nNumber of failed examples: 1\n"
                          "Warning: 1 structure prediction(s) failed (e.g. out of memory). Affinity predictions for those records will be skipped."),
    "seed": "ValueError: 5000000000 is not in bounds, numpy accepts from 0 to 4294967295",
    "bond_atom": "ValueError: Bond constraint references unknown atom: ['A', 12, 'SG']",
    "residue_as_text": ('  File "<path>/schema.py", line 1038, in token_spec_to_ids\n'
                        "    return chain_to_idx[chain_name], residue_index_or_atom_name - 1\n"
                        "TypeError: unsupported operand type(s) for -: 'str' and 'int'"),
    "ligand_atom": ('  File "<path>/schema.py", line 1034, in token_spec_to_ids\n'
                    "    _, _, atom_idx = atom_idx_map[(chain_name, 0, residue_index_or_atom_name)]\nKeyError: ('B', 0, 'O9')"),
    "msa_mix": "ValueError: Cannot mix custom and auto-generated MSAs in the same input!",
    "msa_same_sequence": "ValueError: All proteins with the same sequence must share the same MSA!",
    "msa_missing": "RuntimeError: Missing MSA's in input and --use_msa_server flag not set.",
    "msa_features": ('  File "<path>/featurizerv2.py", line 1735, in process_msa_features\n'
                     "    assert torch.all(msa >= 0) and torch.all(msa < const.num_tokens)\nAssertionError"),
    "msa_server": "Exception: Too many failed attempts for the MSA generation request.",
    "affinity_ligand_too_large": ("ValueError: The ligand for affinity is too large, ligands with more than 128 atoms are not supported in the "
                                  "affinity prediction module"),
    "conformer": "ValueError: Failed to compute 3D conformer for <smiles>",
    "cusolver": "RuntimeError: cusolver error: CUSOLVER_STATUS_INTERNAL_ERROR, when calling `cusolverDnCreate(handle)`.",
    "svd": ("torch._C._LinAlgError: linalg.svd: (Batch element 0): The algorithm failed to converge because the input matrix is "
            "ill-conditioned or has too many repeated singular values (error code: 3)."),
    "dataloader": "RuntimeError: DataLoader worker (pid(s) 1234) exited unexpectedly",
    "template_without_model": "ValueError: CIF file <path>/1abc-sf.cif contains no models",
}

EXPECTED = {
    "no_gpu": NO_GPU_CAUSE,
    "prediction_failed": "The structure prediction failed inside Boltz, most likely because the GPU ran out of memory.",
    "seed": "The random seed is too large.",
    "bond_atom": "A bond constraint names an atom that the residue does not have.",
    "residue_as_text": "A pocket or contact constraint gives text where a residue number belongs.",
    "ligand_atom": "A pocket or contact constraint names a ligand atom that the ligand does not have.",
    "msa_mix": "Some protein chains use an uploaded MSA and others the MSA server; Boltz cannot mix the two in one job.",
    "msa_same_sequence": "Copies of the same protein sequence have different MSA settings.",
    "msa_missing": "Some protein chains had no MSA and the MSA server was not requested.",
    "msa_features": "Boltz could not turn an MSA into model input.",
    "msa_server": "MSA generation via the ColabFold server failed or timed out.",
    "affinity_ligand_too_large": "The affinity ligand is too large: Boltz-2 predicts affinity for ligands of up to 128 heavy atoms.",
    "conformer": "RDKit could not build 3-D coordinates for a ligand.",
    "cusolver": "A numerical or GPU library error (CUDA) stopped the run.",
    "svd": "A numerical or GPU library error (CUDA) stopped the run.",
    "dataloader": "The process was killed - most likely the runtime ran out of RAM.",
    "template_without_model": "The template file has no atomic model.",
}


@pytest.mark.parametrize("kind", sorted(ERRORS))
def test_each_real_failure_gets_its_own_cause_not_the_msa_server(kind):
    assert diagnose_failure(PREAMBLE + ERRORS[kind] + "\n")["likely_cause"] == EXPECTED[kind]


def test_a_normal_run_that_was_killed_is_named_from_the_return_code():
    """A process the system kills (-9) leaves no error in its log; the log ends with ordinary progress lines."""
    log = PREAMBLE + "Number of failed examples: 0\nPredicting property: affinity\nRunning affinity prediction for 2 affinity targets.\n"
    assert "killed" in diagnose_failure(log, return_code=-9)["likely_cause"]
    assert diagnose_failure(log, return_code=137)["likely_cause"] == diagnose_failure(log, return_code=-9)["likely_cause"]
    assert diagnose_failure(log, return_code=1)["likely_cause"] == "Unrecognised error."


def test_the_msa_server_address_alone_is_not_a_failure():
    assert diagnose_failure(PREAMBLE + "something odd happened\n")["likely_cause"] == "Unrecognised error."


def test_no_gpu_explains_how_to_get_one():
    fix = diagnose_failure(PREAMBLE + ERRORS["no_gpu"])["suggested_fix"]
    assert "Change runtime type" in fix and "T4" in fix and "accelerator = cpu" in fix
