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
    assert {item["kind"] for item in result["notes"]} == {"not_compared"}


GLOB = "project/config/*.manifest.json"


def test_mistyped_mapping_is_not_clean(world):
    good = world["mapping"]
    for mapping in ([("project/script-typo/", world["deployed"])],
                    [*good, ("project/script-typo/", world["deployed"])]):
        result = integrity.check(world["clone"], None, GLOB, mapping)
        assert [item["kind"] for item in result["findings"]] == ["unused_mapping"]
        assert result["findings"][0]["surface"] == "project/script-typo/"
    # A second mapping for a subdirectory that an earlier prefix already covers is not a typo.
    assert integrity.check(world["clone"], None, GLOB, [*good, ("project/scripts/fake", world["tmp"])])["clean"]


def test_checking_nothing_is_not_clean(world):
    result = integrity.check(world["clone"], None, GLOB)
    assert [item["kind"] for item in result["findings"]] == ["nothing_compared"]


def test_unreadable_working_tree_is_not_clean(world):
    for wrong in (world["tmp"] / "typo", world["deployed"]):
        result = integrity.check(world["clone"], wrong, GLOB, world["mapping"])
        assert [item["kind"] for item in result["findings"]] == ["working_tree_unreadable"]


@pytest.mark.parametrize("entry", [
    {"tier": "B", "kind": "evaluator"}, {"tier": "B", "path": ""}, {"tier": "B", "path": "#/checks"},
])
def test_protected_entry_without_path_is_not_dropped(world, entry):
    # Beside a valid manifest, so the empty-scope finding does not hide the case.
    (world["clone"] / "project/config/other.manifest.json").write_text(json.dumps(
        {"schema_version": "evolution-manifest.v1", "surfaces": [entry]}))
    result = integrity.check(world["clone"], None, GLOB, world["mapping"])
    assert result["files_checked"] == 1
    finding, = result["findings"]
    assert finding["kind"] == "manifest_error" and finding["surface"].endswith("other.manifest.json")


def test_what_was_left_out_is_listed(world):
    (world["clone"] / "project/config/next.manifest.json").write_text(
        '{"schema_version": "evolution-manifest.v2"}')
    result = integrity.check(world["clone"], None, GLOB, world["mapping"])
    assert result["clean"]
    assert {item["kind"]: item["surface"].split("/")[-1] for item in result["notes"]} == {
        "skipped_manifest": "next.manifest.json", "not_compared": "t.manifest.json"}
