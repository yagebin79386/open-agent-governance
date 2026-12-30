# Changelog

## [0.1.1]

- Fix `check` reporting `CLEAN` when a mapping prefix matched no protected file and nothing was compared.
- Fix `check` silently dropping a protected entry without a path when another entry was valid.
- Report a working tree that Git cannot read, and a run with neither a mapping nor a working tree scan.
- List protected files that were not compared and manifests that were skipped as `notes`.

## [0.1.0]

- Record run provenance and compare protected files with Git HEAD.
- Report unreadable manifests, invalid JSON, unmatched patterns and empty protection scopes as findings.
- Default the Python check to the deploy clone's working tree, root manifests and an empty deployment map.
