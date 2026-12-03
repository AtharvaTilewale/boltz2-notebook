"""Heavy-atom names of the standard residues, as Boltz builds them (boltz/data/const.py, identical in boltz 2.2.1 and
boltz-community 2.10.12; generated, do not edit). A bond constraint on a standard residue must name one of these atoms.
tests/test_residue_atoms.py compares this file with an installed engine."""

REF_ATOMS: dict[str, tuple[str, ...]] = {
    'A': ('P', 'OP1', 'OP2', "O5'", "C5'", "C4'", "O4'", "C3'", "O3'", "C2'", "O2'", "C1'", 'N9', 'C8', 'N7', 'C5', 'C6', 'N6', 'N1', 'C2', 'N3', 'C4'),
    'ALA': ('N', 'CA', 'C', 'O', 'CB'),
    'ARG': ('N', 'CA', 'C', 'O', 'CB', 'CG', 'CD', 'NE', 'CZ', 'NH1', 'NH2'),
    'ASN': ('N', 'CA', 'C', 'O', 'CB', 'CG', 'OD1', 'ND2'),
    'ASP': ('N', 'CA', 'C', 'O', 'CB', 'CG', 'OD1', 'OD2'),
    'C': ('P', 'OP1', 'OP2', "O5'", "C5'", "C4'", "O4'", "C3'", "O3'", "C2'", "O2'", "C1'", 'N1', 'C2', 'O2', 'N3', 'C4', 'N4', 'C5', 'C6'),
    'CYS': ('N', 'CA', 'C', 'O', 'CB', 'SG'),
    'DA': ('P', 'OP1', 'OP2', "O5'", "C5'", "C4'", "O4'", "C3'", "O3'", "C2'", "C1'", 'N9', 'C8', 'N7', 'C5', 'C6', 'N6', 'N1', 'C2', 'N3', 'C4'),
    'DC': ('P', 'OP1', 'OP2', "O5'", "C5'", "C4'", "O4'", "C3'", "O3'", "C2'", "C1'", 'N1', 'C2', 'O2', 'N3', 'C4', 'N4', 'C5', 'C6'),
    'DG': ('P', 'OP1', 'OP2', "O5'", "C5'", "C4'", "O4'", "C3'", "O3'", "C2'", "C1'", 'N9', 'C8', 'N7', 'C5', 'C6', 'O6', 'N1', 'C2', 'N2', 'N3', 'C4'),
    'DN': ('P', 'OP1', 'OP2', "O5'", "C5'", "C4'", "O4'", "C3'", "O3'", "C2'", "C1'"),
    'DT': ('P', 'OP1', 'OP2', "O5'", "C5'", "C4'", "O4'", "C3'", "O3'", "C2'", "C1'", 'N1', 'C2', 'O2', 'N3', 'C4', 'O4', 'C5', 'C7', 'C6'),
    'G': ('P', 'OP1', 'OP2', "O5'", "C5'", "C4'", "O4'", "C3'", "O3'", "C2'", "O2'", "C1'", 'N9', 'C8', 'N7', 'C5', 'C6', 'O6', 'N1', 'C2', 'N2', 'N3', 'C4'),
    'GLN': ('N', 'CA', 'C', 'O', 'CB', 'CG', 'CD', 'OE1', 'NE2'),
    'GLU': ('N', 'CA', 'C', 'O', 'CB', 'CG', 'CD', 'OE1', 'OE2'),
    'GLY': ('N', 'CA', 'C', 'O'),
    'HIS': ('N', 'CA', 'C', 'O', 'CB', 'CG', 'ND1', 'CD2', 'CE1', 'NE2'),
    'ILE': ('N', 'CA', 'C', 'O', 'CB', 'CG1', 'CG2', 'CD1'),
    'LEU': ('N', 'CA', 'C', 'O', 'CB', 'CG', 'CD1', 'CD2'),
    'LYS': ('N', 'CA', 'C', 'O', 'CB', 'CG', 'CD', 'CE', 'NZ'),
    'MET': ('N', 'CA', 'C', 'O', 'CB', 'CG', 'SD', 'CE'),
    'N': ('P', 'OP1', 'OP2', "O5'", "C5'", "C4'", "O4'", "C3'", "O3'", "C2'", "O2'", "C1'"),
    'PHE': ('N', 'CA', 'C', 'O', 'CB', 'CG', 'CD1', 'CD2', 'CE1', 'CE2', 'CZ'),
    'PRO': ('N', 'CA', 'C', 'O', 'CB', 'CG', 'CD'),
    'SER': ('N', 'CA', 'C', 'O', 'CB', 'OG'),
    'THR': ('N', 'CA', 'C', 'O', 'CB', 'OG1', 'CG2'),
    'TRP': ('N', 'CA', 'C', 'O', 'CB', 'CG', 'CD1', 'CD2', 'NE1', 'CE2', 'CE3', 'CZ2', 'CZ3', 'CH2'),
    'TYR': ('N', 'CA', 'C', 'O', 'CB', 'CG', 'CD1', 'CD2', 'CE1', 'CE2', 'CZ', 'OH'),
    'U': ('P', 'OP1', 'OP2', "O5'", "C5'", "C4'", "O4'", "C3'", "O3'", "C2'", "O2'", "C1'", 'N1', 'C2', 'O2', 'N3', 'C4', 'O4', 'C5', 'C6'),
    'UNK': ('N', 'CA', 'C', 'O', 'CB'),
    'VAL': ('N', 'CA', 'C', 'O', 'CB', 'CG1', 'CG2'),
}

LETTER_TO_RESIDUE: dict[str, dict[str, str]] = {
    'protein': {'A': 'ALA', 'R': 'ARG', 'N': 'ASN', 'D': 'ASP', 'C': 'CYS', 'E': 'GLU', 'Q': 'GLN', 'G': 'GLY', 'H': 'HIS', 'I': 'ILE', 'L': 'LEU', 'K': 'LYS', 'M': 'MET', 'F': 'PHE', 'P': 'PRO', 'S': 'SER', 'T': 'THR', 'W': 'TRP', 'Y': 'TYR', 'V': 'VAL', 'X': 'UNK', 'J': 'UNK', 'B': 'UNK', 'Z': 'UNK', 'O': 'UNK', 'U': 'UNK'},
    'dna': {'A': 'DA', 'G': 'DG', 'C': 'DC', 'T': 'DT', 'N': 'DN'},
    'rna': {'A': 'A', 'G': 'G', 'C': 'C', 'U': 'U', 'N': 'N'},
}
