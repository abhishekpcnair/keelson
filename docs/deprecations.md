# Deprecations and breaking values changes

This page lists every values key that was removed, narrowed or given a new default since a release.
Read it before you upgrade.

`make verify` runs `hack/schema_compat.py`. It compares `values.schema.json` and `values.yaml` with the newest `v*` release tag. It fails when a key was removed, its type or enum got narrower, or its default changed. A key named here in backticks passes, and so do the keys below it.

To add an entry, write one row: the key, the release that changes it, what changed and what to do.

| Key | Changed in | What changed | What to do |
|---|---|---|---|
| `policy` | v0.1.0 | Removed. Keelson does not install Kyverno through v0.3 (ADR 0006, #114). | Remove `policy:` from your values. |
| `profiles[].groups` | v0.1.0 | Must now be a list of `{name, role}`. Before, any value was accepted by the schema and then rejected at render time (#66). | Nothing. No working values used it. |
