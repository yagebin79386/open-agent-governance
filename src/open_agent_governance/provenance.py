from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any

HARNESS_KINDS = {"contract", "harness"}
CONFIG_KINDS = {"config", "weights"}
EVALUATOR_KINDS = {"evaluator"}
DIGEST_LEN = 12
UNKNOWN = "unknown"


def _surface_specs(manifest: dict[str, Any], kinds: set[str]) -> list[tuple[str, str | None]]:
    """(file, fragment) pairs behind the manifest surfaces of the given kinds.

    Abstract pointers (`<entity-graph: ...>`) are skipped — no file to hash.
    """
    specs: set[tuple[str, str | None]] = set()
    for surface in manifest.get("surfaces", []):
        if surface.get("kind") not in kinds:
            continue
        path, _, fragment = surface["path"].partition("#")
        if path.startswith("<") or "*" in path:
            continue
        specs.add((path, fragment or None))
    return sorted(specs, key=lambda s: (s[0], s[1] or ""))


def _fragment_values(doc: Any, parts: list[str]) -> list[Any]:
    """Resolve a JSON-Pointer-ish fragment; `*` fans out over a list or dict."""
    if not parts:
        return [doc]
    head, rest = parts[0], parts[1:]
    if head == "*":
        items = doc if isinstance(doc, list) else list(doc.values()) if isinstance(doc, dict) else []
        out: list[Any] = []
        for item in items:
            out.extend(_fragment_values(item, rest))
        return out
    if isinstance(doc, dict) and head in doc:
        return _fragment_values(doc[head], rest)
    if isinstance(doc, list) and head.isdigit() and int(head) < len(doc):
        return _fragment_values(doc[int(head)], rest)
    return []


def digest(specs: list[tuple[str, str | None]], repo_root: Path) -> tuple[str, list[str]]:
    """Hash resolved fragments or whole files and return covered labels."""
    hasher = hashlib.sha256()
    covered: list[str] = []
    for path_str, fragment in specs:
        path = repo_root / path_str
        if not path.is_file():
            continue
        label = path.name + (f"#{fragment}" if fragment else "")
        hasher.update(label.encode())
        if fragment:
            try:
                values = _fragment_values(json.loads(path.read_text()),
                                          [p for p in fragment.split("/") if p])
            except Exception:
                values = []
            if values:
                hasher.update(json.dumps(values, sort_keys=True, ensure_ascii=False).encode())
            else:
                hasher.update(path.read_bytes())
        else:
            hasher.update(path.read_bytes())
        covered.append(label)
    if not covered:
        return UNKNOWN, []
    return hasher.hexdigest()[:DIGEST_LEN], covered


def _substrate_version(explicit: str | None = None) -> str:
    """Resolve the platform revision from argument, environment or checkout."""
    if explicit:
        return explicit
    env = os.environ.get("AGENT_SUBSTRATE_VERSION")
    if env:
        return env
    root = os.environ.get("AGENT_ROOT")
    if not root:
        return UNKNOWN
    try:
        out = subprocess.run(
            ["git", "-C", root, "rev-parse", "--short=12", "HEAD"],
            capture_output=True, text=True, timeout=5,
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except Exception:
        pass
    return UNKNOWN


def build(manifest: dict[str, Any], *, repo_root: Path, model: str | None = None,
          substrate: str | None = None,
          profile: str | None = None, run_id: str | None = None) -> dict[str, Any]:
    """Build a UTC-stamped provenance record for one run."""
    harness_version, harness_covered = digest(_surface_specs(manifest, HARNESS_KINDS), repo_root)
    config_version, config_covered = digest(_surface_specs(manifest, CONFIG_KINDS), repo_root)
    evaluator_version, evaluator_covered = digest(
        _surface_specs(manifest, EVALUATOR_KINDS), repo_root)

    return {
        "schema_version": "pipeline-provenance.v1",
        "pipeline_id": manifest.get("pipeline_id"),
        "harness_version": harness_version,
        "config_version": config_version,
        "evaluator_version": evaluator_version,
        # An unrecorded model is stated, not omitted — a silent gap here would
        # let a model swap masquerade as a harness improvement.
        "model_version": model or os.environ.get("AGENT_MODEL_VERSION") or UNKNOWN,
        # Same discipline for the platform underneath: an upgrade must never
        # masquerade as (or hide inside) a harness/config improvement.
        "substrate_version": _substrate_version(substrate),
        "profile": profile or manifest.get("owner_profile"),
        "run_id": run_id or os.environ.get("AGENT_RUN_ID"),
        "harness_surfaces": harness_covered,
        "config_surfaces": config_covered,
        "evaluator_surfaces": evaluator_covered,
        "stamped_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
