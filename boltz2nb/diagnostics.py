"""Turn a Boltz log into a likely cause and a concrete fix."""
from __future__ import annotations

import re

# Order matters: the first match wins. Every rule matches an error message, never a line a normal run prints: boltz 2.10 prints
# "MSA server enabled: https://api.colabfold.com" at the start of every run that uses the server, so a rule on the host name blamed the
# MSA server for every later failure.
NO_GPU_CAUSE = "This runtime has no GPU."
NO_GPU_FIX = ("In Colab: Runtime > Change runtime type > T4 GPU (or better), then run the notebook again from the first cell. "
              "On your own machine without a GPU, add accelerator = cpu to run_params.txt (very slow).")
_HOST_RAM_FIX = ("Use a runtime with more RAM (Runtime > Change runtime type > High-RAM, or an L4/A100 runtime), or reduce the job: "
                 "max_msa_seqs 1024 or less, diffusion_samples 1, and split very large complexes.")

_RULES: list[tuple[str, str, str]] = [
    (r"No supported gpu backend found|Found no NVIDIA driver|CUDA driver initialization failed|no CUDA-capable device is detected",
     NO_GPU_CAUSE, NO_GPU_FIX),
    (r"CUDA out of memory|OutOfMemoryError|CUBLAS_STATUS_ALLOC_FAILED",
     "GPU ran out of memory.",
     "Reduce max_msa_seqs (e.g. 1024), diffusion_samples (1) and max_parallel_samples (1); split very large complexes; use an A100/L4 runtime."),
    # boltz 2.10 catches an error inside the prediction step, prints this warning and exits normally, without a structure
    (r"structure prediction\(s\) failed \(e\.g\. out of memory\)",
     "The structure prediction failed inside Boltz, most likely because the GPU ran out of memory.",
     "Reduce max_msa_seqs (e.g. 1024), diffusion_samples (1) and max_parallel_samples (1), split very large complexes, or use an L4/A100 runtime."),
    (r"is not in bounds, numpy accepts from",
     "The random seed is too large.",
     "Use a seed between 0 and 4294967295, or leave it empty for a random one."),
    (r"Could not parse SMILES|Invalid SMILES|rdkit.*None|Explicit valence",
     "The ligand SMILES could not be parsed by RDKit.",
     "Check the SMILES string (aromaticity, ring closures, charges). PubChem's 'Isomeric SMILES' field is a safe source."),
    (r"Failed to compute \w* ?conformer",
     "RDKit could not build 3-D coordinates for a ligand.",
     "Check the SMILES (charges, stereo centres, unusual elements), or give the ligand as a CCD code if it has one."),
    (r"ligand for affinity is too large",
     "The affinity ligand is too large: Boltz-2 predicts affinity for ligands of up to 128 heavy atoms.",
     "Untick affinity for this ligand, or use a smaller ligand."),
    (r"Bond constraint references unknown atom|Bond constraint residue index is not an integer|Bond constraint atom was not properly specified",
     "A bond constraint names an atom that the residue does not have.",
     "Residues are numbered from 1 along the sequence you entered. Check that the residue at that number is the one you mean and use its PDB "
     "atom name, for example SG for cysteine, NZ for lysine, OG for serine; a ligand atom needs its name in the ligand."),
    (r"residue_index_or_atom_name - 1|unsupported operand type\(s\) for -: 'str' and 'int'",
     "A pocket or contact constraint gives text where a residue number belongs.",
     "For a protein, DNA or RNA chain give the residue number (1, 2, ...); an atom name is only used for a ligand chain."),
    (r"atom_idx_map\[\(chain_name, 0, residue_index_or_atom_name\)\]",
     "A pocket or contact constraint names a ligand atom that the ligand does not have.",
     "For a ligand chain give one of its atom names as Boltz reads them (the CCD atom names for a CCD code), or constrain a residue of the "
     "protein instead."),
    (r"Template chain \S+ assigned for template.* is not one of the protein chains",
     "The template chain you named is not in the template file, as Boltz reads it.",
     "Leave the template chain empty to use every protein chain of the file. Boltz names the chains of a .pdb template A1, B1, ... while a .cif "
     "keeps A, B, ... so with a .pdb either use those names or upload the .cif."),
    (r"CIF file .* contains no models",
     "The template file has no atomic model.",
     "It looks like a structure-factor or map file (for example 1abc-sf.cif): download the model file (1abc.cif) from the PDB instead."),
    # A template is read while the input is parsed; an unknown ligand inside it raises the CCD error below, so this rule must come first.
    (r"parsed_template = parse_(?:pdb|mmcif)\(|boltz[/\\]data[/\\]parse[/\\](?:pdb|mmcif)\.py",
     "A template file could not be read by Boltz.",
     "Boltz reads templates with its mmCIF reader. With boltz 2.2.1 (Python 3.12 runtimes) a .pdb template needs SEQRES records, which structures "
     "written by Boltz do not have: use the .cif instead (or the file from RCSB). A template that holds a ligand missing from the Chemical Component Dictionary (Boltz names its own ligands LIG1) "
     "fails as well: remove the ligand's HETATM records, or use a protein-only structure."),
    (r"CCD component .* not found|not in CCD",
     "A CCD code (ligand or modification) is unknown to Boltz.",
     "Use the 3-letter code exactly as in the PDB Chemical Component Dictionary, or provide a SMILES instead."),
    (r"Cannot mix custom and auto-generated MSAs",
     "Some protein chains use an uploaded MSA and others the MSA server; Boltz cannot mix the two in one job.",
     "Upload an MSA for every protein chain, or use the server for all of them; a chain can also run without an MSA (single sequence)."),
    (r"All proteins with the same sequence must share the same MSA",
     "Copies of the same protein sequence have different MSA settings.",
     "Give every copy of a sequence the same MSA setting, or enter it once with several chain IDs (for example A,B)."),
    (r"Missing MSA's in input and --use_msa_server flag not set",
     "Some protein chains had no MSA and the MSA server was not requested.",
     "Fixed in notebook v2.1.4: run the setup cell with NOTEBOOK_VERSION v2.1.4 or later. Or set every protein chain's MSA explicitly."),
    (r"process_msa_features|assert torch\.all\(msa >= 0\)",
     "Boltz could not turn an MSA into model input.",
     "If you uploaded an MSA, use an .a3m (or Boltz .csv) MSA made for exactly this chain: its first sequence must be the chain itself. "
     "Otherwise run the chain with the server MSA or without an MSA."),
    # real trouble with the ColabFold server only: its error messages, never the host name a normal run prints
    (r"Too many failed attempts for the MSA generation request|requests\.exceptions\.\w+|urllib3\.exceptions|HTTPError|Max retries exceeded|"
     r"Read timed out|MMseqs2 API",
     "MSA generation via the ColabFold server failed or timed out.",
     "Retry later, upload a precomputed .a3m MSA, or set the chain to single-sequence mode (msa: empty)."),
    (r"Chain ID .* used more than once|Duplicate",
     "Duplicate chain IDs in the input.",
     "Give every chain a unique single-letter ID."),
    (r"No such file or directory.*(templates?|\.cif|\.pdb)",
     "A template or MSA file path does not exist in the runtime.",
     "Re-upload the file in the parameter step; Colab files are lost when the runtime restarts."),
    (r"affinity.*(ligand|binder)|binder .* not found",
     "Affinity was requested for a chain that is not a small-molecule ligand.",
     "Affinity is only supported for ligand chains; disable it for protein-protein jobs."),
    (r"matches none of the token layouts|LayoutMismatch",
     "The confidence arrays and the written structure use an unexpected token convention (engine version mismatch).",
     "Ranking metrics and affinity are still reported; send the run_context.json plus the model PDB so the layout can be supported."),
    (r"CUSOLVER_STATUS|CUBLAS_STATUS|CUDA error:|cuDNN error|linalg\.\w+: .*failed to converge",
     "A numerical or GPU library error (CUDA) stopped the run.",
     "Restart the runtime (Runtime > Restart session) and run the job again, if needed with another seed; if it repeats, try another GPU type."),
    (r"^Killed$|SIGKILL|MemoryError|DataLoader worker \(pid\(s\) [\d, ]+\) exited unexpectedly",
     "The process was killed - most likely the runtime ran out of RAM.",
     _HOST_RAM_FIX),
    (r"ModuleNotFoundError|ImportError",
     "A Python dependency is missing or incompatible.",
     "Re-run the setup cell with FORCE_REINSTALL=True; on Python 3.13 the setup installs boltz-community."),
    (r"yaml\.(?:scanner|parser|constructor|reader)|YAMLError|ScannerError|ParserError|ValidationError",
     "The input YAML is malformed or violates the Boltz schema.",
     "Regenerate params.yaml with the parameter builder; quote SMILES containing ':' or '#'."),
]


# Boltz does not stop when it cannot process an input: it logs this line, skips the input and exits with code 0.
_SKIPPED = re.compile(r"Failed to process (\S+?)\. Skipping\. Error: (.+?)\.?\s*$", re.MULTILINE)


def diagnose_failure(log_text: str, return_code: int | None = None) -> dict[str, str]:
    """``return_code`` is the engine's exit status: -9 (or 137 from a shell) means the system killed it, which the log itself rarely says."""
    text = log_text or ""
    for pattern, cause, fix in _RULES:
        if re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE):
            return {"likely_cause": cause, "suggested_fix": fix}
    if return_code in (-9, 137):
        return {"likely_cause": "The process was killed - most likely the runtime ran out of RAM.", "suggested_fix": _HOST_RAM_FIX}
    skipped = _SKIPPED.search(text)
    if skipped:
        return {"likely_cause": "Boltz could not process the input and skipped it.",
                "suggested_fix": f"The engine reported: {skipped.group(2)}. Check the part of the input this points to (sequence, SMILES or CCD code, "
                                 "template, MSA file) and run again."}
    tail = "\n".join(text.strip().splitlines()[-5:])
    return {"likely_cause": "Unrecognised error.", "suggested_fix": f"Inspect the log tail:\n{tail}"}
