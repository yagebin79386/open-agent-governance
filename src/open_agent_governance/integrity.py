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
                findings: list[dict[str, str]] | None = None) -> set[str]:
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


def check(deploy_clone: Path, agent_clone: Path | None | _Default = _Default.DEPLOY_CLONE,
          manifest_glob: str = "*.manifest.json",
          deploy_map: list[tuple[str, Path]] | None = None) -> dict[str, Any]:
    """Compare protected files with HEAD and report working tree edits."""
    if agent_clone is _Default.DEPLOY_CLONE:
        agent_clone = deploy_clone
    if deploy_map is None:
        deploy_map = []
    findings: list[dict[str, str]] = []
    surfaces = sorted(tierb_paths(deploy_clone, manifest_glob, findings))
    checked = 0

    for repo_path in surfaces:
        expected = git_head_blob(deploy_clone, repo_path)
        if expected is None:
            findings.append({"surface": repo_path, "kind": "missing_in_git",
                             "detail": "protected file absent from deploy clone HEAD"})
            continue
        deployed = deployed_path_of(repo_path, deploy_map)
        if deployed is None:
            continue
        if not deployed.exists():
            findings.append({"surface": repo_path, "kind": "missing_deployed",
                             "detail": f"expected at {deployed}"})
            continue
        checked += 1
        if deployed.read_bytes() != expected:
            findings.append({"surface": repo_path, "kind": "deployed_drift",
                             "detail": f"{deployed} differs from deploy-clone HEAD"})

    if agent_clone and (agent_clone / ".git").exists():
        proc = subprocess.run(["git", "-C", str(agent_clone), "status", "--porcelain"],
                              capture_output=True, text=True)
        for line in proc.stdout.splitlines():
            path = line[3:].strip().strip('"')
            if path in surfaces:
                findings.append({"surface": path, "kind": "working_clone_edit",
                                 "detail": f"uncommitted change in {agent_clone} ({line[:2].strip()})"})

    return {"surfaces_declared": len(surfaces), "files_checked": checked,
            "clean": not findings, "findings": findings}
