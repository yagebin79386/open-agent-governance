from __future__ import annotations

import glob
import json
import subprocess
from enum import Enum
from typing import Any
from pathlib import Path


class _Default(Enum):
    DEPLOY_CLONE = "deploy_clone"


def tierb_paths(deploy_clone: Path, manifest_glob: str,
                findings: list[dict[str, str]] | None = None,
                notes: list[dict[str, str]] | None = None) -> set[str]:
    """Collect protected paths and report manifest problems when requested."""
    paths: set[str] = set()
    matches = sorted(glob.glob(str(deploy_clone / manifest_glob)))
    for manifest_path in matches:
        try:
            manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            if findings is not None:
                findings.append({"surface": manifest_path, "kind": "manifest_error",
                                 "detail": str(exc)})
            continue
        if not isinstance(manifest, dict) or manifest.get("schema_version") != "evolution-manifest.v1":
            if notes is not None:
                notes.append({"surface": manifest_path, "kind": "skipped_manifest",
                              "detail": "schema_version is not evolution-manifest.v1"})
            continue
        surfaces = manifest.get("surfaces", [])
        if not isinstance(surfaces, list) or any(
            not isinstance(surface, dict) or not isinstance(surface.get("path", ""), str)
            for surface in surfaces
        ):
            if findings is not None:
                findings.append({"surface": manifest_path, "kind": "manifest_error",
                                 "detail": "surfaces must be an array of objects with string paths"})
            continue
        for surface in surfaces:
            if surface.get("tier") != "B":
                continue
            path = surface.get("path", "").split("#", 1)[0].strip()
            if path:
                paths.add(path)
            elif findings is not None:
                # The author marked something as protected; dropping it would leave it unwatched.
                findings.append({"surface": manifest_path, "kind": "manifest_error",
                                 "detail": "tier B entry without a file path"})
    if findings is not None and not paths:
        if matches:
            findings.append({"surface": manifest_glob, "kind": "no_protected_files",
                             "detail": "no protected files declared in matching manifests"})
        else:
            findings.append({"surface": manifest_glob, "kind": "no_manifests",
                             "detail": f"no matching manifests in {deploy_clone}"})
    return paths


def git_head_blob(clone: Path, repo_path: str) -> bytes | None:
    """Read a Git HEAD blob or return None on failure."""
    proc = subprocess.run(["git", "-C", str(clone), "show", f"HEAD:{repo_path}"],
                          capture_output=True)
    return proc.stdout if proc.returncode == 0 else None


def deployed_path_of(repo_path: str, deploy_map: list[tuple[str, Path]]) -> Path | None:
    """Map the first matching prefix to a flat deployment directory."""
    for prefix, target_dir in deploy_map:
        if repo_path.startswith(prefix):
            return target_dir / Path(repo_path).name
    return None


def _working_tree_findings(clone: Path, surfaces: list[str]) -> list[dict[str, str]]:
    """Protected files with uncommitted changes, or the reason they could not be read."""
    proc = subprocess.run(["git", "-C", str(clone), "status", "--porcelain"],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        return [{"surface": str(clone), "kind": "working_tree_unreadable",
                 "detail": proc.stderr.strip() or "git status failed"}]
    findings = []
    for line in proc.stdout.splitlines():
        path = line[3:].strip().strip('"')
        if path in surfaces:
            findings.append({"surface": path, "kind": "working_clone_edit",
                             "detail": f"uncommitted change in {clone} ({line[:2].strip()})"})
    return findings


def check(deploy_clone: Path, agent_clone: Path | None | _Default = _Default.DEPLOY_CLONE,
          manifest_glob: str = "*.manifest.json",
          deploy_map: list[tuple[str, Path]] | None = None) -> dict[str, Any]:
    """Compare protected files with HEAD and report working tree edits."""
    if agent_clone is _Default.DEPLOY_CLONE:
        agent_clone = deploy_clone
    if deploy_map is None:
        deploy_map = []
    findings: list[dict[str, str]] = []
    notes: list[dict[str, str]] = []
    surfaces = sorted(tierb_paths(deploy_clone, manifest_glob, findings, notes))
    checked = 0

    for repo_path in surfaces:
        expected = git_head_blob(deploy_clone, repo_path)
        if expected is None:
            findings.append({"surface": repo_path, "kind": "missing_in_git",
                             "detail": "protected file absent from deploy clone HEAD"})
            continue
        deployed = deployed_path_of(repo_path, deploy_map)
        if deployed is None:
            notes.append({"surface": repo_path, "kind": "not_compared",
                          "detail": "no mapping leads to a deployed copy"})
            continue
        if not deployed.exists():
            findings.append({"surface": repo_path, "kind": "missing_deployed",
                             "detail": f"expected at {deployed}"})
            continue
        checked += 1
        if deployed.read_bytes() != expected:
            findings.append({"surface": repo_path, "kind": "deployed_drift",
                             "detail": f"{deployed} differs from deploy-clone HEAD"})

    if surfaces:      # without protected files the scope itself is already a finding
        for prefix, target_dir in deploy_map:
            # A mistyped prefix would otherwise compare nothing and still report a clean deployment.
            if not any(repo_path.startswith(prefix) for repo_path in surfaces):
                findings.append({"surface": prefix, "kind": "unused_mapping",
                                 "detail": f"no protected file path starts with this prefix, "
                                           f"nothing compared in {target_dir}"})
        if agent_clone:
            findings.extend(_working_tree_findings(agent_clone, surfaces))
        elif not deploy_map:
            findings.append({"surface": manifest_glob, "kind": "nothing_compared",
                             "detail": "no mapping given and the working tree scan is off"})

    return {"surfaces_declared": len(surfaces), "files_checked": checked,
            "clean": not findings, "findings": findings, "notes": notes}
