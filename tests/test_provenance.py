import json
import pytest
from open_agent_governance import provenance as prov


@pytest.fixture
def root(tmp_path, monkeypatch):
    for name in ("MODEL_VERSION", "SUBSTRATE_VERSION", "RUN_ID"):
        monkeypatch.delenv("AGENT_" + name, raising=False)
    monkeypatch.setenv("AGENT_ROOT", str(tmp_path / "missing"))
    return tmp_path


@pytest.fixture
def manifest(root):
    surfaces = []
    for path, kind in [
        ("agents/instructions.md", "contract"),
        ("config/topic-dictionary.json", "config"),
        ("scripts/judge.py", "evaluator"),
        ("config/run.manifest.json#/systemic_rule", "evaluator"),
    ]:
        surfaces.append({"path": path, "kind": kind})
        file = root / path.split("#")[0]
        file.parent.mkdir(exist_ok=True)
        file.write_text("{}")
    doc = {"surfaces": surfaces, "model_routing": {}, "systemic_rule": {"recur_threshold": 2}}
    (root / "config/run.manifest.json").write_text(json.dumps(doc))
    return doc


def test_builds_both_digests(manifest, root):
    record = prov.build(manifest, repo_root=root)
    assert record["harness_version"] != prov.UNKNOWN
    assert record["config_version"] != prov.UNKNOWN
    assert record["harness_version"] != record["config_version"]


def test_digests_are_deterministic(manifest, root):
    a = prov.build(manifest, repo_root=root)
    b = prov.build(manifest, repo_root=root)
    assert a["harness_version"] == b["harness_version"]
    assert a["config_version"] == b["config_version"]


def test_editing_a_contract_moves_only_the_harness_digest(manifest, root):
    before = prov.build(manifest, repo_root=root)
    contract = root / "agents/instructions.md"
    contract.write_text(contract.read_text() + "\n<!-- an edit -->\n")
    after = prov.build(manifest, repo_root=root)

    assert after["harness_version"] != before["harness_version"]
    assert after["config_version"] == before["config_version"]


def test_editing_config_moves_only_the_config_digest(manifest, root):
    before = prov.build(manifest, repo_root=root)
    topics = root / "config/topic-dictionary.json"
    topics.write_text(topics.read_text() + "\n")
    after = prov.build(manifest, repo_root=root)

    assert after["config_version"] != before["config_version"]
    assert after["harness_version"] == before["harness_version"]


def test_missing_model_is_stated_not_omitted(manifest, root, monkeypatch):
    monkeypatch.delenv("AGENT_MODEL_VERSION", raising=False)
    record = prov.build(manifest, repo_root=root)
    assert record["model_version"] == "unknown"


def test_model_from_env(manifest, root, monkeypatch):
    monkeypatch.setenv("AGENT_MODEL_VERSION", "openrouter/some-cheap-model")
    assert prov.build(manifest, repo_root=root)["model_version"] == \
        "openrouter/some-cheap-model"


def test_explicit_model_beats_env(manifest, root, monkeypatch):
    monkeypatch.setenv("AGENT_MODEL_VERSION", "from-env")
    assert prov.build(manifest, repo_root=root, model="explicit")["model_version"] == "explicit"


# --- substrate: the platform underneath is an attribution axis too ----------

def test_missing_substrate_is_stated_not_omitted(manifest, root, monkeypatch):
    monkeypatch.delenv("AGENT_SUBSTRATE_VERSION", raising=False)
    monkeypatch.setenv("AGENT_ROOT", str(root / "no-checkout-here"))
    record = prov.build(manifest, repo_root=root)
    assert record["substrate_version"] == "unknown"


def test_unrelated_git_cwd_is_not_substrate(manifest, root, monkeypatch):
    monkeypatch.delenv("AGENT_ROOT")
    assert prov.build(manifest, repo_root=root)["substrate_version"] == "unknown"


def test_substrate_from_env(manifest, root, monkeypatch):
    monkeypatch.setenv("AGENT_SUBSTRATE_VERSION", "45cacef4abcd")
    assert prov.build(manifest, repo_root=root)["substrate_version"] == "45cacef4abcd"


def test_explicit_substrate_beats_env(manifest, root, monkeypatch):
    monkeypatch.setenv("AGENT_SUBSTRATE_VERSION", "from-env")
    assert prov.build(manifest, repo_root=root,
                      substrate="explicit")["substrate_version"] == "explicit"


def test_substrate_probed_from_checkout(manifest, root, monkeypatch):
    import os as _os
    import subprocess as _sp
    repo = root / "runtime"
    repo.mkdir()
    env = {**_os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    _sp.run(["git", "init", "-q"], cwd=repo, check=True, env=env)
    (repo / "f").write_text("x")
    _sp.run(["git", "add", "f"], cwd=repo, check=True, env=env)
    _sp.run(["git", "commit", "-qm", "c"], cwd=repo, check=True, env=env)
    head = _sp.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=repo,
                   capture_output=True, text=True, check=True, env=env).stdout.strip()
    monkeypatch.delenv("AGENT_SUBSTRATE_VERSION", raising=False)
    monkeypatch.setenv("AGENT_ROOT", str(repo))
    assert prov.build(manifest, repo_root=root)["substrate_version"] == head


def test_unknown_when_no_surfaces_resolve(manifest, root):
    record = prov.build(manifest, repo_root=root / "empty")
    assert record["harness_version"] == "unknown"
    assert record["config_surfaces"] == []


# --- rollup attribution ----------------------------------------------------

def test_editing_the_evaluator_moves_only_the_evaluator_digest(manifest, root):
    before = prov.build(manifest, repo_root=root)
    assert before["evaluator_version"] != prov.UNKNOWN

    gate_file = root / "scripts/judge.py"
    gate_file.write_text(gate_file.read_text() + "\n# a new check\n")
    after = prov.build(manifest, repo_root=root)

    assert after["evaluator_version"] != before["evaluator_version"]
    assert after["harness_version"] == before["harness_version"]
    assert after["config_version"] == before["config_version"]


def test_routing_edit_moves_no_digest(manifest, root):
    before = prov.build(manifest, repo_root=root)

    manifest_file = root / "config/run.manifest.json"
    doc = json.loads(manifest_file.read_text())
    assert "model_routing" in doc, "manifest no longer declares a routing baseline?"
    doc["model_routing"] = {"edited": "a completely different routing table"}
    manifest_file.write_text(json.dumps(doc))  # note: also reformats the file
    after = prov.build(manifest, repo_root=root)

    assert after["evaluator_version"] == before["evaluator_version"]
    assert after["harness_version"] == before["harness_version"]
    assert after["config_version"] == before["config_version"]


def test_systemic_rule_edit_moves_the_evaluator_digest(manifest, root):
    before = prov.build(manifest, repo_root=root)

    manifest_file = root / "config/run.manifest.json"
    doc = json.loads(manifest_file.read_text())
    doc["systemic_rule"]["recur_threshold"] = 99
    manifest_file.write_text(json.dumps(doc))
    after = prov.build(manifest, repo_root=root)

    assert after["evaluator_version"] != before["evaluator_version"]
    assert after["harness_version"] == before["harness_version"]
    assert after["config_version"] == before["config_version"]



def test_fragment_digest(root):
    (root / "data").write_text('{"items": [{"x": 1}, {"x": 2}]}')
    value, labels = prov.digest([("data", "/items/*/x")], root)
    assert labels == ["data#/items/*/x"]
    assert value == prov.hashlib.sha256(b"data#/items/*/x[1, 2]").hexdigest()[:12]
    fallback, _ = prov.digest([("data", "/missing")], root)
    assert fallback == prov.hashlib.sha256(b"data#/missing" + (root / "data").read_bytes()).hexdigest()[:12]
