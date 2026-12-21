"""Read-only inventory of the optional research environment store."""
import argparse
import json
from pathlib import Path
import re

import yaml


def inventory(root: Path) -> dict:
    entries = []
    for kind in ("python", "moose"):
        for path in sorted((root / kind).glob("*")):
            if not re.fullmatch(r"[a-f0-9]{64}", path.name) or not path.is_dir():
                continue
            refs = []
            for ref in sorted((path / "refs").glob("*")):
                target = Path(ref.read_text().rstrip("\n"))
                if target.is_absolute() and target.is_symlink() and target.resolve() == (path / "prefix").resolve():
                    refs.append(str(target))
            ready = (path / "ready").is_file() and (path / "prefix").is_dir()
            entries.append(dict(kind=kind, key=path.name, refs=refs, ready=ready))
    candidates = []
    for i, left in enumerate(entries):
        for right in entries[i + 1:]:
            if left["kind"] != right["kind"] or not (left["ready"] and right["ready"]):
                continue
            paths = [root / entry["kind"] / entry["key"] for entry in (left, right)]
            if paths[0].joinpath("platform").read_bytes() != paths[1].joinpath("platform").read_bytes():
                continue
            a, b = (yaml.safe_load(path.joinpath("declaration").read_text()) for path in paths)
            if isinstance(a, dict) and isinstance(b, dict):
                changed = sorted(str(k) for k in a.keys() | b.keys() if a.get(k) != b.get(k))
                candidates.append(dict(left=left["key"], right=right["key"], changed_sections=changed))
    return dict(entries=entries,
                unreferenced=[e["key"] for e in entries if e["ready"] and not e["refs"]],
                comparison_candidates=candidates)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, default=Path.home() / ".local/share/research-envs")
    args = parser.parse_args()
    print(json.dumps(inventory(args.store.expanduser().resolve()), indent=2))
