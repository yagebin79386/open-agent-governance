import json
import os
import subprocess
from pathlib import Path

import pytest


def test_readme(capsys):
    readme = Path("README.md").read_text()
    exec(readme.split("```python\n")[1].split("```")[0], {})
    assert capsys.readouterr().out == readme.split("```text\n")[1].split("```")[0]


def test_stamp(tmp_path):
    manifest = tmp_path / "run.json"
    manifest.write_text("{}")
    output = tmp_path / "records/out.json"
    result = subprocess.run(["agent-governance", "provenance", "--manifest", manifest,
                             "--model", "demo", "--out", output], check=True, capture_output=True)
    assert result.stdout == output.read_bytes()
    assert json.loads(result.stdout)["model_version"] == "demo"


def test_check_readme(tmp_path):
    example = Path("README.md").read_text().split("<!-- check-example -->")[1]
    command = example.split("```sh\n")[1].split("```")[0]
    expected = example.split("```text\n")[1].split("```")[0]
    provenance = example.split("```sh\n")[2].split("```")[0]
    result = subprocess.run(["sh", "-e", "-c", command + provenance], cwd=tmp_path,
                            env={**os.environ, "TMPDIR": str(tmp_path)},
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == expected + next(tmp_path.glob("*/repo/record.json")).read_text()


@pytest.mark.parametrize("broken", [
    "{",
    '{"schema_version":"evolution-manifest.v1","surfaces":null}',
    '{"schema_version":"evolution-manifest.v1","surfaces":{}}',
    '{"schema_version":"evolution-manifest.v1","surfaces":[null]}',
    '{"schema_version":"evolution-manifest.v1","surfaces":[{"tier":"B","path":42}]}',
])
def test_broken_sibling_prevents_clean_check(tmp_path, broken):
    manifest = {
        "schema_version": "evolution-manifest.v1",
        "surfaces": [{"path": "rules.md", "tier": "B"}],
    }
    (tmp_path / "run.manifest.json").write_text(json.dumps(manifest))
    (tmp_path / "rules.md").write_text("rules")
    (tmp_path / "ignored.manifest.json").write_text(json.dumps({
        "schema_version": "evolution-manifest.v2", "surfaces": None,
    }))
    for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "initial"]):
        subprocess.run(["git", "-c", "user.name=Demo", "-c", "user.email=demo@example.org",
                        *args], cwd=tmp_path, check=True)

    command = ["agent-governance", "check", "--json"]
    result = subprocess.run(command, cwd=tmp_path, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["clean"]

    sibling = tmp_path / "broken.manifest.json"
    sibling.write_text(broken)
    result = subprocess.run(command, cwd=tmp_path, capture_output=True)
    assert result.returncode == 1, result.stderr
    report = json.loads(result.stdout)
    assert not report["clean"]
    assert report["surfaces_declared"] == 1
    finding, = report["findings"]
    assert finding["kind"] == "manifest_error"
    assert Path(finding["surface"]).name == sibling.name


@pytest.mark.parametrize(("pattern", "expected"), [
    ("typo*", ["no_manifests"]),
    ("run.*", ["no_protected_files"]),
    ("broken.*", ["manifest_error", "no_protected_files"]),
    ("blocked.*", ["manifest_error", "no_protected_files"]),
    ("*.manifest.json", ["manifest_error", "manifest_error", "no_protected_files"]),
])
def test_manifest_findings(tmp_path, pattern, expected):
    (tmp_path / "run.manifest.json").write_text(json.dumps({
        "schema_version": "evolution-manifest.v1",
        "surfaces": [{"path": "free.md", "tier": "A"}],
    }))
    (tmp_path / "broken.manifest.json").write_text("{")
    (tmp_path / "blocked.manifest.json").mkdir()
    result = subprocess.run(["agent-governance", "check", "--json",
                             "--manifest-glob", pattern], cwd=tmp_path, capture_output=True)
    assert result.returncode == 1
    report = json.loads(result.stdout)
    assert not report["clean"]
    assert [item["kind"] for item in report["findings"]] == expected
    if pattern.startswith("*"):
        assert [Path(item["surface"]).name for item in report["findings"][:2]] == [
            "blocked.manifest.json", "broken.manifest.json"]
