# Open Agent Governance

Open source AI agent governance toolkit for provenance and protected files.

```sh
pip install open-agent-governance
```

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from open_agent_governance import build

with TemporaryDirectory() as directory:
    root = Path(directory)
    (root / "rules.md").write_text("Review changes")
    manifest = {"surfaces": [{"kind": "contract", "path": "rules.md"}]}
    record = build(manifest, repo_root=root, model="demo", run_id="42")
    print(record["run_id"], record["model_version"], record["harness_surfaces"])
```

Output

```text
42 demo ['rules.md']
```

## Why

The caller associates this metadata with an artifact by saving the record
alongside it. The record neither signs nor verifies the artifact.
Separate digests for instructions
(contract and harness), data (config and weights), and evaluators tell you
which inputs changed. A JSON fragment such as `rules.json#/checks` isolates
one subtree. Unresolved fragments use the whole file.

The model and platform default to AGENT_MODEL_VERSION and AGENT_SUBSTRATE_VERSION.
The platform falls back to Git HEAD only when AGENT_ROOT identifies a checkout.
Missing versions are recorded as unknown. AGENT_RUN_ID supplies the default run ID.

## Manifest format

A manifest is a UTF-8 JSON object describing the inputs to a pipeline.
Each entry in `surfaces` describes one input. The table covers all fields
used by this package. Extra fields are ignored.

| Field | Required | Value |
| --- | --- | --- |
| `schema_version` | For `check` | The string `evolution-manifest.v1` identifies version 1 of the manifest format. Check skips other versions. Provenance ignores this field. |
| `pipeline_id` | Optional | Pipeline name or ID, such as `review`. Copied to the provenance record. |
| `owner_profile` | Optional | Profile name, such as `team`. Supplies the record's profile unless overridden by `--profile`. |
| `surfaces` | For a passing check | Array of input objects. Omission means an empty array. Across matching manifests, declare at least one protected file. |
| `surfaces[].path` | For each input | File path relative to the repository root, optionally followed by a JSON fragment such as `#/checks`. Check reports a protected entry without one. |
| `surfaces[].kind` | For provenance | `contract` or `harness` for instructions, `config` or `weights` for data, `evaluator` for evaluation code. Other values are skipped. Check ignores kind. |
| `surfaces[].tier` | For protection | **`"tier": "B"` marks the entire file as protected**, including when path has a fragment. `A`, other values and omission leave it unprotected. Provenance ignores tier. |

Provenance skips missing files, paths starting with `<` and file paths
containing `*`. Inside a fragment, use slash-separated keys, zero-based
array indices or `*` to select all children.

## Check a deployment

The deploy clone is the Git checkout whose working tree supplies the
manifests and whose latest commit (HEAD) supplies the expected file bytes.
Run this example with Git and the installed CLI. It creates a temporary
repository and a sibling deployment directory. The complete manifest is
written to `review.manifest.json`.

<!-- check-example -->
```sh
demo=$(mktemp -d "${TMPDIR:-/tmp}/agent-governance.XXXXXXXX")
cd "$demo"
git init -q repo
mkdir deployed
cd repo
mkdir scripts
printf 'Review changes\n' > scripts/rules.md
cat > review.manifest.json <<'JSON'
{
  "schema_version": "evolution-manifest.v1",
  "pipeline_id": "review",
  "owner_profile": "team",
  "surfaces": [
    {"path": "scripts/rules.md", "kind": "contract", "tier": "B"}
  ]
}
JSON
git add scripts/rules.md review.manifest.json
git -c user.name=Demo -c user.email=demo@example.org commit -qm initial
cp scripts/rules.md ../deployed/
agent-governance check --map scripts/ ../deployed
printf 'Skip review\n' > ../deployed/rules.md
status=0
agent-governance check --map scripts/ ../deployed || status=$?
echo "exit code $status"
```

```text
Declared protected files: 1, Checked deployed files: 1, CLEAN
Declared protected files: 1, Checked deployed files: 1, DRIFT FOUND
[deployed_drift] scripts/rules.md: ../deployed/rules.md differs from deploy-clone HEAD
exit code 1
```

From the same repository, record provenance using the manifest above.

```sh
agent-governance provenance --manifest review.manifest.json --repo-root . --out record.json
```

Check defaults to the current directory (`--deploy-clone`) and searches
its root for `*.manifest.json`. Use a quoted pattern such as
`--manifest-glob 'config/*.manifest.json'` to change the search.
Each unreadable file or invalid JSON document produces a finding.
So does an unmatched pattern, zero protected files, a protected entry
without a path, a mapping prefix that no protected file starts with and a
working tree that Git cannot read.
Any finding means `DRIFT FOUND` and exit code 1. Otherwise check prints
`CLEAN` and exits 0.

Every protected path must exist in HEAD. Repeat `--map PREFIX DIRECTORY`
to compare copies byte for byte. The first matching prefix wins and the
copy uses the file's basename. Without mappings, zero copies are checked and
only the working tree scan runs. Turning that off as well is a finding.
Check lists what it left out below the result: `not_compared` for a
protected file without a mapping, `skipped_manifest` for a manifest with
another schema version. These notes do not change the exit code.
Use `--json` to see `files_checked`, `findings` and `notes`.

The working tree scan defaults to the deploy clone. Use `--agent-clone PATH`
to scan another checkout or `--agent-clone ""` to skip it. The scan matches
paths from `git status --porcelain` after stripping the status prefix,
surrounding whitespace and double quotes. Renames and Git-escaped paths
can be missed. In Python, `check(Path("."))` uses the same defaults and
`agent_clone=None` skips the scan.

Related projects [fail-closed-gate](https://github.com/yagebin79386/fail-closed-gate)
and [schedule-sentinel](https://github.com/yagebin79386/schedule-sentinel).
