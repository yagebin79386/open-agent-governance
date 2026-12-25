from open_agent_governance import integrity
import json
import subprocess

import pytest

MANIFEST = {
    "schema_version": "evolution-manifest.v1",
    "pipeline_id": "t", "owner_profile": "pm",
    "signals": [{"id": "s", "kind": "verdict", "latency": "immediate", "source_glob": "x"}],
    "failure_taxonomy": ["x"],
    "systemic_rule": {"recur_threshold": 2, "window_days": 7},
    "surfaces": [
        {"path": "project/scripts/fake-gate.py", "tier": "B", "kind": "evaluator"},
        {"path": "project/agents/free.md", "tier": "A", "kind": "contract"},
        {"path": "project/config/t.manifest.json#/systemic_rule", "tier": "B", "kind": "evaluator"},
    ],
}


@pytest.fixture
def world(tmp_path):
    """A deploy clone with one committed Tier-B script + a deployed copy."""
    clone = tmp_path / "clone"
    scripts_dir = clone / "project" / "scripts"
    config_dir = clone / "project" / "config"
    scripts_dir.mkdir(parents=True)
    config_dir.mkdir(parents=True)
    (scripts_dir / "fake-gate.py").write_text("GATE = 1\n", encoding="utf-8")
    (config_dir / "t.manifest.json").write_text(json.dumps(MANIFEST), encoding="utf-8")
    for cmd in (["git", "init", "-q"], ["git", "add", "-A"],
                ["git", "-c", "user.email=t@t", "-c", "user.name=t",
                 "commit", "-qm", "init"]):
        subprocess.run(cmd, cwd=clone, check=True, capture_output=True)

    deployed_dir = tmp_path / "deployed"
    deployed_dir.mkdir()
    (deployed_dir / "fake-gate.py").write_text("GATE = 1\n", encoding="utf-8")
    mapping = [("project/scripts/", deployed_dir)]
    return {"mapping": mapping, "clone": clone, "deployed": deployed_dir, "tmp": tmp_path}


def test_clean_tree_is_clean(world):
    result = integrity.check(world["clone"], None, "project/config/*.manifest.json", world["mapping"])
    assert result["clean"], result["findings"]
    assert result["files_checked"] == 1          # fake-gate.py; manifest has no deploy map here


def test_tier_a_surfaces_are_not_checked(world):
    paths = integrity.tierb_paths(world["clone"], "project/config/*.manifest.json")
    assert "project/agents/free.md" not in paths
    # Fragment stripped from the manifest self-reference.
    assert "project/config/t.manifest.json" in paths


def test_deployed_drift_is_found(world):
    (world["deployed"] / "fake-gate.py").write_text("GATE = 1\nreturn []\n", encoding="utf-8")
    result = integrity.check(world["clone"], None, "project/config/*.manifest.json", world["mapping"])
    assert not result["clean"]
    kinds = {f["kind"] for f in result["findings"]}
    assert "deployed_drift" in kinds


def test_uncommitted_working_clone_edit_is_found(world):
    agent_clone = world["tmp"] / "agent"
    subprocess.run(["git", "clone", "-q", str(world["clone"]), str(agent_clone)],
                   check=True, capture_output=True)
    gate = agent_clone / "project" / "scripts" / "fake-gate.py"
    gate.write_text("GATE = 1\n# loosened\n", encoding="utf-8")

    result = integrity.check(world["clone"], agent_clone,
                             "project/config/*.manifest.json", world["mapping"])
    assert not result["clean"]
    finds = [f for f in result["findings"] if f["kind"] == "working_clone_edit"]
    assert finds and finds[0]["surface"] == "project/scripts/fake-gate.py"


def test_missing_deployed_file_is_reported_not_skipped(world):
    (world["deployed"] / "fake-gate.py").unlink()
    result = integrity.check(world["clone"], None, "project/config/*.manifest.json", world["mapping"])
    assert not result["clean"]
    assert any(f["kind"] == "missing_deployed" for f in result["findings"])


@pytest.mark.parametrize("content", [b"GATE = 1\r\n", b"\x00\xff"])
def test_deployed_bytes_must_match(world, content):
    deployed = world["deployed"] / "fake-gate.py"
    deployed.write_bytes(content)
    args = (world["clone"], None, "project/config/*.manifest.json", world["mapping"])
    assert integrity.check(*args)["findings"][0]["kind"] == "deployed_drift"


def test_helpers_and_cli(world):
    clone = world["clone"]
    path = "project/scripts/fake-gate.py"
    assert integrity.git_head_blob(clone, path) == b"GATE = 1\n"
    assert integrity.deployed_path_of(path, world["mapping"]) == world["deployed"] / "fake-gate.py"
    cmd = ["agent-governance", "check", "--deploy-clone", clone, "--json",
           "--manifest-glob", "project/config/*.manifest.json", "--map", *world["mapping"][0]]
    text_cmd = [arg for arg in cmd if arg != "--json"]
    assert b"CLEAN" in subprocess.run(text_cmd, capture_output=True, check=True).stdout
    assert subprocess.run(cmd, capture_output=True).returncode == 0
    (world["deployed"] / "fake-gate.py").write_bytes(b"GATE = 1\r\n")
    result = subprocess.run(cmd, capture_output=True)
    assert result.returncode == 1
    assert json.loads(result.stdout)["findings"][0]["kind"] == "deployed_drift"
    assert b"DRIFT FOUND" in subprocess.run(text_cmd, capture_output=True).stdout


def test_check_defaults(world):
    clone = world["clone"]
    manifest = clone / "project/config/t.manifest.json"
    (clone / manifest.name).write_bytes(manifest.read_bytes())
    (clone / "project/scripts/fake-gate.py").write_text("edited")
    result = integrity.check(clone)
    assert result["files_checked"] == 0
    assert [item["kind"] for item in result["findings"]] == ["working_clone_edit"]
