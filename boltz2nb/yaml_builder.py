"""Build and validate Boltz input YAML from the GUI payload or a Python dict.

Payload shape (what ``param_gen.py``'s JavaScript sends)::

    {"sequences": [{"type": "protein"|"dna"|"rna"|"ligand", "data": {...}}, ...],
     "constraints": {"bonds": [...], "pockets": [...], "contacts": [...]},
     "templates": [{"path": ..., "chain_id": [...], "template_id": [...], "force": bool, "threshold": float}],
     "properties": {"affinity_binder": "B"}}

The output follows the Boltz schema documented at
https://github.com/jwohlwend/boltz/blob/main/docs/prediction.md.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from .ligand import CCD_RE

PROTEIN_ALPHABET = set("ACDEFGHIKLMNPQRSTVWYX")
DNA_ALPHABET = set("ACGTN")
RNA_ALPHABET = set("ACGUN")
ALPHABETS = {"protein": PROTEIN_ALPHABET, "dna": DNA_ALPHABET, "rna": RNA_ALPHABET}
POLYMER_TYPES = ("protein", "dna", "rna")


class SpecError(ValueError):
    """Raised when the user specification cannot become a valid Boltz input."""


# ---------------------------------------------------------------- YAML dumper
class IdList(list):
    """Chain-id lists are emitted in flow style: ``id: [A, B]``."""


class QuotedString(str):
    """SMILES are always single-quoted so YAML never mis-parses ``#``/``:``."""


class _Dumper(yaml.SafeDumper):
    pass


_Dumper.add_representer(IdList, lambda d, data: d.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=True))
_Dumper.add_representer(QuotedString, lambda d, data: d.represent_scalar("tag:yaml.org,2002:str", data, style="'"))
_Dumper.add_representer(str, lambda d, data: d.represent_scalar("tag:yaml.org,2002:str", data))


def dump_yaml(data: dict[str, Any]) -> str:
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, default_flow_style=False, indent=2, width=10_000)


# ---------------------------------------------------------------- cleaning
def clean_ids(values) -> IdList:
    if isinstance(values, str):
        values = values.split(",")
    return IdList(str(v).strip().upper().replace(" ", "") for v in values if str(v).strip())


def clean_token_list(values) -> list[str]:
    if isinstance(values, str):
        values = values.split(",")
    return [str(v).strip() for v in values if str(v).strip()]


def clean_sequence(seq) -> str:
    return re.sub(r"\s+", "", str(seq or "")).upper()


def _ref(value):
    """Residue references may be integers (index) or strings (atom name for ligands)."""
    s = str(value).strip()
    try:
        return int(s)
    except ValueError:
        return s


def smiles_is_valid(smiles: str) -> tuple[bool, str]:
    """Validate SMILES (text checks always, chemistry with RDKit when available); (True, '') when RDKit is missing and the text is fine."""
    from .ligand import describe_smiles
    d = describe_smiles(smiles)
    if d["valid"] is False:
        return False, f"Ligand SMILES '{smiles}': {d['message']}"
    return True, ""


# ---------------------------------------------------------------- building
def build_sequences(raw_sequences: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entry in raw_sequences:
        etype = str(entry.get("type", "")).lower()
        item = entry.get("data", {}) or {}
        ids = clean_ids(item.get("id", []))
        if not ids:
            raise SpecError(f"{etype or 'entity'} entry is missing a chain ID.")
        if etype in POLYMER_TYPES:
            seq = clean_sequence(item.get("sequence", ""))
            if not seq:
                raise SpecError(f"{etype} chain {list(ids)} has an empty sequence.")
            bad = sorted(set(seq) - ALPHABETS[etype])
            if bad:
                raise SpecError(f"{etype} chain {list(ids)} contains invalid characters: {''.join(bad)}.")
            poly: dict[str, Any] = {"id": ids, "sequence": seq}
            msa = item.get("msa")
            if etype == "protein" and msa not in (None, ""):
                poly["msa"] = str(msa).strip()
            mods = []
            for mod in item.get("modifications", []) or []:
                pos, ccd = mod.get("position"), str(mod.get("ccd", "")).strip().upper()
                if pos in (None, "") or not ccd:
                    continue
                pos = int(pos)
                if not (1 <= pos <= len(seq)):
                    raise SpecError(f"Modification position {pos} is outside chain {list(ids)} (length {len(seq)}).")
                mods.append({"position": pos, "ccd": ccd})
            if mods:
                poly["modifications"] = mods
            if item.get("cyclic"):
                poly["cyclic"] = True
            out.append({etype: poly})
        elif etype == "ligand":
            lig: dict[str, Any] = {"id": ids}
            ccd = str(item.get("ccd", "")).strip().upper()
            smiles = str(item.get("smiles", "")).strip()
            if bool(ccd) == bool(smiles):
                raise SpecError(f"Ligand {list(ids)} must have exactly one of CCD code or SMILES.")
            if ccd:
                if not CCD_RE.fullmatch(ccd):
                    raise SpecError(f"Ligand {list(ids)}: '{ccd}' is not a CCD code (1 to 5 letters or digits, for example SAH, ATP, HEM).")
                lig["ccd"] = ccd
            else:
                ok, msg = smiles_is_valid(smiles)
                if not ok:
                    raise SpecError(msg)
                lig["smiles"] = QuotedString(smiles)
            out.append({"ligand": lig})
        else:
            raise SpecError(f"Unsupported entity type: {etype!r}.")
    return out


def _polymers(sequences: list[dict[str, Any]]) -> dict[str, tuple[str, str, set[int]]]:
    """chain id -> (entity type, sequence, modified positions) for every protein, DNA and RNA chain."""
    out: dict[str, tuple[str, str, set[int]]] = {}
    for s in sequences:
        (etype, body), = s.items()
        if etype in POLYMER_TYPES:
            mods = {int(m["position"]) for m in body.get("modifications", []) or []}
            for cid in body["id"]:
                out[cid] = (etype, body["sequence"], mods)
    return out


def _residue_number(value, where: str) -> int:
    try:
        n = int(str(value).strip())
    except ValueError:
        raise SpecError(f"{where}: '{value}' is not a residue number (1, 2, ...).") from None
    if n < 1:
        raise SpecError(f"{where}: residue numbers start at 1 (got {n}).")
    return n


def _check_residue(chain: str, number: int, polymers: dict[str, tuple[str, str, set[int]]], where: str) -> None:
    etype, seq, _ = polymers[chain]
    if number > len(seq):
        raise SpecError(f"{where}: chain {chain} has {len(seq)} residues, so there is no residue {number}.")


def _check_bond_atom(chain: str, number: int, atom: str, polymers: dict[str, tuple[str, str, set[int]]], where: str) -> None:
    """Boltz stops with 'Bond constraint references unknown atom' when the residue at that number lacks the atom; say which residue it is."""
    from .residue_atoms import LETTER_TO_RESIDUE, REF_ATOMS
    etype, seq, mods = polymers[chain]
    _check_residue(chain, number, polymers, where)
    if number in mods:
        return                                   # a modified residue: its atoms come from its CCD entry, not checked here
    name = LETTER_TO_RESIDUE[etype].get(seq[number - 1], "")
    atoms = REF_ATOMS.get(name)
    if atoms and atom not in atoms:
        raise SpecError(f"{where}: residue {number} of chain {chain} is {name} ({seq[number - 1]}), which has no atom '{atom}'. "
                        f"Its atoms: {', '.join(atoms)}. Residues are numbered from 1 along the sequence.")


def _check_token(chain: str, ref, chains: dict[str, str], polymers: dict[str, tuple[str, str, set[int]]], where: str):
    """A pocket or contact token is a residue number on a protein/DNA/RNA chain and an atom name on a ligand chain (as Boltz reads it)."""
    if chains[chain] == "ligand":
        if isinstance(ref, int):
            raise SpecError(f"{where}: chain {chain} is a ligand, so give one of its atom names (for example C1), not a residue number.")
        return ref
    if not isinstance(ref, int):
        raise SpecError(f"{where}: chain {chain} is a {chains[chain]} chain, so give a residue number (1 to "
                        f"{len(polymers[chain][1])}), not '{ref}'.")
    if ref < 1:
        raise SpecError(f"{where}: residue numbers start at 1 (got {ref}).")
    _check_residue(chain, ref, polymers, where)
    return ref


def check_msa_settings(sequences: list[dict[str, Any]]) -> None:
    """The two MSA rules Boltz enforces only after the job has started (and, for uploads, after the MSA server was asked)."""
    def kind(m):
        return "server" if m in (None, "") else ("none" if m == "empty" else "upload")
    prots = [(list(s["protein"]["id"]), s["protein"]["sequence"], s["protein"].get("msa")) for s in sequences if "protein" in s]
    uploaded = [c for ids, _, m in prots if kind(m) == "upload" for c in ids]
    server = [c for ids, _, m in prots if kind(m) == "server" for c in ids]
    if uploaded and server:
        raise SpecError(f"Boltz cannot mix uploaded and server MSAs in one job: chain(s) {', '.join(uploaded)} use an uploaded MSA and "
                        f"{', '.join(server)} the server (Auto). Upload an MSA for every protein chain, or set the others to None.")
    by_sequence: dict[str, list[tuple[list[str], Any]]] = {}
    for ids, seq, m in prots:
        by_sequence.setdefault(seq, []).append((ids, m))
    for items in by_sequence.values():
        if len({str(m or "") for _, m in items}) > 1:
            chains_ = ", ".join(c for ids, _ in items for c in ids)
            raise SpecError(f"Chains {chains_} have the same sequence but different MSA settings, which Boltz does not accept. Choose the same "
                            "MSA option for each, or enter the sequence once with all its chain IDs (for example A,B).")


def msa_file_warnings(path: str, sequence: str, chain: str) -> list[str]:
    """What a quick look at an uploaded .a3m shows will go wrong: a first sequence that is not the chain, or characters Boltz cannot read."""
    p = Path(str(path))
    if p.suffix.lower() != ".a3m" or not p.is_file():
        return []
    try:
        lines = [ln.strip() for ln in p.read_text(errors="replace").splitlines() if ln.strip()]
    except OSError:
        return []
    rows = [ln for ln in lines if not ln.startswith(">") and not ln.startswith("#")]
    if not rows:
        return [f"Chain {chain}: the uploaded MSA {p.name} has no sequences."]
    out = []
    query = re.sub(r"[a-z.\-]", "", rows[0])
    if query != sequence:
        out.append(f"Chain {chain}: the first sequence of {p.name} is not the chain's sequence ({len(query)} vs {len(sequence)} residues); "
                   "Boltz expects an MSA made for exactly this chain.")
    bad = sorted({c for r in rows for c in r if not (c.isalpha() or c == "-")})
    if bad:
        out.append(f"Chain {chain}: {p.name} contains characters Boltz cannot read ({' '.join(bad)}); use an .a3m with letters and '-' only.")
    return out


def needs_msa_server(yaml_text_or_doc) -> bool:
    """True when a protein chain has no MSA of its own (no ``msa`` or an empty one): Boltz then needs ``--use_msa_server``.
    (Asking only whether *some* chain names an MSA left the other chains without one when a chain was set to ``msa: empty``.)"""
    doc = yaml.safe_load(yaml_text_or_doc) if isinstance(yaml_text_or_doc, str) else yaml_text_or_doc
    for s in (doc or {}).get("sequences", []) or []:
        if isinstance(s, dict) and "protein" in s:
            msa = (s["protein"] or {}).get("msa")
            if msa is None or str(msa).strip() == "":
                return True
    return False


def _all_chain_ids(sequences: list[dict[str, Any]]) -> dict[str, str]:
    """Map chain id -> entity type; raises on duplicates."""
    seen: dict[str, str] = {}
    for s in sequences:
        (etype, body), = s.items()
        for cid in body["id"]:
            if cid in seen:
                raise SpecError(f"Chain ID '{cid}' is used more than once.")
            seen[cid] = etype
    return seen


def build_constraints(raw: dict[str, Any], chains: dict[str, str],
                      polymers: dict[str, tuple[str, str, set[int]]] | None = None) -> list[dict[str, Any]]:
    constraints: list[dict[str, Any]] = []
    polymers = polymers or {}

    def check_chain(cid: str, where: str):
        if cid not in chains:
            raise SpecError(f"{where} references unknown chain '{cid}'. Known chains: {sorted(chains)}.")

    for b in raw.get("bonds", []) or []:
        a1 = [str(b.get("chain1", "")).strip().upper(), b.get("res1", 1), str(b.get("atom1", "")).strip()]
        a2 = [str(b.get("chain2", "")).strip().upper(), b.get("res2", 1), str(b.get("atom2", "")).strip()]
        if not (a1[0] and a1[2] and a2[0] and a2[2]):
            continue
        for a in (a1, a2):
            check_chain(a[0], "Bond")
            a[1] = _residue_number(a[1] if a[1] not in (None, "") else 1, "Bond")
            if a[0] in polymers:
                _check_bond_atom(a[0], a[1], a[2], polymers, "Bond")
            elif a[1] != 1:
                raise SpecError(f"Bond: chain {a[0]} is a ligand, which Boltz reads as a single residue: use residue 1.")
        constraints.append({"bond": {"atom1": a1, "atom2": a2}})

    for p in raw.get("pockets", []) or []:
        binder = str(p.get("binder", "")).strip().upper()
        contacts = []
        for tok in p.get("contacts", []) or []:
            chain, ref = str(tok.get("chain", "")).strip().upper(), str(tok.get("ref", "")).strip()
            if chain and ref:
                check_chain(chain, "Pocket contact")
                contacts.append([chain, _check_token(chain, _ref(ref), chains, polymers, "Pocket contact") if polymers else _ref(ref)])
        if not (binder and contacts):
            continue
        check_chain(binder, "Pocket binder")
        d: dict[str, Any] = {"binder": binder, "contacts": contacts}
        if p.get("max_distance") not in (None, "", 0):
            d["max_distance"] = float(p["max_distance"])
        if p.get("force"):
            d["force"] = True
        constraints.append({"pocket": d})

    for c in raw.get("contacts", []) or []:
        ch1, r1 = str(c.get("chain1", "")).strip().upper(), str(c.get("ref1", "")).strip()
        ch2, r2 = str(c.get("chain2", "")).strip().upper(), str(c.get("ref2", "")).strip()
        if not (ch1 and r1 and ch2 and r2):
            continue
        check_chain(ch1, "Contact"); check_chain(ch2, "Contact")
        t1 = _check_token(ch1, _ref(r1), chains, polymers, "Contact") if polymers else _ref(r1)
        t2 = _check_token(ch2, _ref(r2), chains, polymers, "Contact") if polymers else _ref(r2)
        d = {"token1": [ch1, t1], "token2": [ch2, t2]}
        if c.get("max_distance") not in (None, "", 0):
            d["max_distance"] = float(c["max_distance"])
        if c.get("force"):
            d["force"] = True
        constraints.append({"contact": d})
    return constraints


_BOLTZ_LIGAND = re.compile(r"LIG\d?")        # how Boltz labels a ligand it writes (LIG in a .pdb, LIG1 in a .cif): not in the Chemical Component Dictionary


def template_file_warnings(path: str, template_ids: list[str]) -> list[str]:
    """What a quick look at a template file shows will make Boltz stop (nothing is rejected, the engine decides). The missing-SEQRES stop is
    boltz 2.2.1's (Python 3.12 runtimes); boltz-community 2.10.12 (Python 3.13) reads such a file.

    Boltz skips an input it cannot read and exits normally, so without this the first sign would be a finished run without a structure.
    """
    file = Path(path)
    if not file.is_file():
        return []
    try:
        text = file.read_bytes()[:20_000_000].decode("utf-8", errors="ignore")
    except OSError:
        return []
    name, found = file.name, []
    from .install import engine_version
    community = (engine_version() or "").startswith("boltz-community")      # boltz-community 2.10 reads a .pdb template without SEQRES
    if file.suffix.lower() == ".pdb":
        if not community and not any(line.startswith("SEQRES") for line in text.splitlines()):
            found.append(f"Template {name} has no SEQRES records. Boltz reads a .pdb template's sequence from them and stops without them "
                         "(structures written by Boltz have none): use the .cif file instead.")
        if any(re.fullmatch(r"[A-Za-z]", t) for t in template_ids):
            found.append(f"Template {name}: Boltz names the chains of a .pdb template A1, B1, ... so a template chain such as 'A' is not found. "
                         "Leave the template chain empty to use every protein chain, or use the .cif file (its chains keep the names A, B, ...).")
        ligand = any(_BOLTZ_LIGAND.fullmatch(line[17:20].strip()) for line in text.splitlines() if line.startswith("HETATM"))
    else:
        ligand = any(_BOLTZ_LIGAND.fullmatch(word) for line in text.splitlines() for word in line.split())
    if ligand:
        found.append(f"Template {name} contains a ligand named LIG or LIG1, which is how Boltz labels a ligand it writes. Boltz cannot read such a ligand "
                     "back (it is not in the Chemical Component Dictionary): remove its HETATM records, or use a protein-only structure.")
    return found


def build_templates(raw: list[dict[str, Any]], chains: dict[str, str], warnings: list[str] | None = None) -> list[dict[str, Any]]:
    templates = []
    for t in raw or []:
        path = str(t.get("path", "")).strip()
        if not path:
            continue
        ext = Path(path).suffix.lower()
        if ext == ".cif" or ext == ".mmcif":
            tmpl: dict[str, Any] = {"cif": path}
        elif ext == ".pdb":
            tmpl = {"pdb": path}
        else:
            raise SpecError(f"Template '{path}' must be a .pdb, .cif or .mmcif file.")
        chain_ids = clean_token_list(t.get("chain_id", []))
        template_ids = clean_token_list(t.get("template_id", []))
        for cid in chain_ids:
            if cid.upper() not in chains:
                raise SpecError(f"Template chain_id '{cid}' does not match any input chain.")
            if chains[cid.upper()] != "protein":
                raise SpecError(f"Templates are only supported for protein chains (chain '{cid}').")
        if chain_ids:
            tmpl["chain_id"] = [c.upper() for c in chain_ids] if len(chain_ids) > 1 else chain_ids[0].upper()
        if template_ids:
            tmpl["template_id"] = template_ids if len(template_ids) > 1 else template_ids[0]
        if warnings is not None:
            warnings.extend(template_file_warnings(path, template_ids))
        if t.get("force"):
            tmpl["force"] = True
            if t.get("threshold") not in (None, ""):
                tmpl["threshold"] = float(t["threshold"])
        templates.append(tmpl)
    return templates


def normalize_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Accept both GUI payload dialects and return the typed (v2) form.

    v1 sends Boltz-shaped entries ``{"protein": {...}}`` / ``{"ligand": {...}}`` and
    ``properties: [{"affinity": {"binder": "B"}}]``; v2 sends ``{"type": ..., "data": ...}``
    and ``properties: {"affinity_binder": "B"}``.
    """
    if not isinstance(payload, dict) or "sequences" not in payload:
        raise SpecError('Invalid data structure: "sequences" key missing.')
    out = dict(payload)
    seqs = []
    for entry in payload.get("sequences", []) or []:
        if isinstance(entry, dict) and "type" in entry and "data" in entry:
            seqs.append(entry)
        elif isinstance(entry, dict) and len(entry) == 1:
            (etype, body), = entry.items()
            seqs.append({"type": etype, "data": dict(body or {})})
        else:
            raise SpecError(f"Unrecognised sequence entry: {entry!r}")
    out["sequences"] = seqs
    props = payload.get("properties")
    if isinstance(props, list):
        binder = None
        for item in props:
            if isinstance(item, dict) and "affinity" in item:
                binder = (item["affinity"] or {}).get("binder")
        out["properties"] = {"affinity_binder": binder} if binder else {}
    elif props is None:
        out["properties"] = {}
    out.setdefault("constraints", {})
    out.setdefault("templates", [])
    return out


def build_yaml(payload: dict[str, Any]) -> dict[str, Any]:
    """Convert the GUI payload (either dialect) into a Boltz schema dict (raises SpecError)."""
    payload = normalize_payload(payload)
    data: dict[str, Any] = {"version": 1}
    data["sequences"] = build_sequences(payload.get("sequences", []))
    if not data["sequences"]:
        raise SpecError("At least one entity is required.")
    chains = _all_chain_ids(data["sequences"])
    check_msa_settings(data["sequences"])
    msa_warnings = [w for s in data["sequences"] if "protein" in s and s["protein"].get("msa") not in (None, "", "empty")
                    for w in msa_file_warnings(s["protein"]["msa"], s["protein"]["sequence"], s["protein"]["id"][0])]
    if msa_warnings:
        data.setdefault("_warnings", []).extend(msa_warnings)

    constraints = build_constraints(payload.get("constraints", {}) or {}, chains, _polymers(data["sequences"]))
    if constraints:
        data["constraints"] = constraints
    template_warnings: list[str] = []
    templates = build_templates(payload.get("templates", []) or [], chains, template_warnings)
    if templates:
        data["templates"] = templates
    if template_warnings:
        data.setdefault("_warnings", []).extend(template_warnings)

    binder = (payload.get("properties", {}) or {}).get("affinity_binder")
    if binder:
        binder = str(binder).strip().upper()
        if binder not in chains:
            raise SpecError(f"Affinity binder '{binder}' is not a defined chain.")
        if chains[binder] != "ligand":
            raise SpecError("Boltz-2 affinity is only defined for small-molecule ligand chains, "
                            f"but '{binder}' is a {chains[binder]} chain.")
        ligands = [c for c, t in chains.items() if t == "ligand"]
        data["properties"] = [{"affinity": {"binder": binder}}]
        if len(ligands) > 1:
            data.setdefault("_warnings", []).append(
                "Boltz-2 affinity was trained on single-ligand complexes; results with several "
                "ligand chains are less reliable.")
        from .affinity import affinity_issues
        errors, warnings = affinity_issues(data)
        if errors:
            raise SpecError(" ".join(errors))
        if warnings:
            data.setdefault("_warnings", []).extend(warnings)
    return data


def pop_warnings(data: dict[str, Any]) -> list[str]:
    return data.pop("_warnings", [])


def spec_summary(data: dict[str, Any]) -> dict[str, Any]:
    """Small description used by the GUI status line and the report."""
    kinds: dict[str, int] = {}
    n_polymer_residues = 0
    for s in data["sequences"]:
        (etype, body), = s.items()
        kinds[etype] = kinds.get(etype, 0) + len(body["id"])
        if etype in POLYMER_TYPES:
            n_polymer_residues += len(body["sequence"]) * len(body["id"])
    return {
        "entities": kinds,
        "polymer_residues": n_polymer_residues,
        "has_affinity": "properties" in data,
        "n_constraints": len(data.get("constraints", [])),
        "n_templates": len(data.get("templates", [])),
        "single_sequence_chains": sum(1 for s in data["sequences"] if "protein" in s and s["protein"].get("msa") == "empty"),
    }


def write_yaml(data: dict[str, Any], path: Path | str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_yaml(data))
    return path


def yaml_has_explicit_msa(yaml_text: str) -> bool:
    return bool(re.search(r"^[ \t]*msa\s*:", yaml_text, flags=re.MULTILINE))


def simple_spec(protein: str | list[str], ligand_smiles: str | None = None, ligand_ccd: str | None = None,
                affinity: bool = False, msa: str | None = None,
                dna: list[str] | None = None, rna: list[str] | None = None) -> dict[str, Any]:
    """Programmatic helper to create a payload without the GUI (used by batch mode)."""
    chains = [protein] if isinstance(protein, str) else list(protein)
    ids = iter("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    seqs = []
    for seq in chains:
        d: dict[str, Any] = {"id": [next(ids)], "sequence": seq}
        if msa:
            d["msa"] = msa
        seqs.append({"type": "protein", "data": d})
    for seq in dna or []:
        seqs.append({"type": "dna", "data": {"id": [next(ids)], "sequence": seq}})
    for seq in rna or []:
        seqs.append({"type": "rna", "data": {"id": [next(ids)], "sequence": seq}})
    binder = None
    if ligand_smiles or ligand_ccd:
        binder = next(ids)
        seqs.append({"type": "ligand", "data": {"id": [binder], "smiles": ligand_smiles or "", "ccd": ligand_ccd or ""}})
    payload: dict[str, Any] = {"sequences": seqs, "constraints": {}, "templates": [], "properties": {}}
    if affinity and binder:
        payload["properties"]["affinity_binder"] = binder
    return payload
