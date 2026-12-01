# Deprecations and breaking values changes

This page lists every values key that was removed, narrowed or given a new default since a release. It also lists the released golden scenarios that `make verify` skips.
Read it before you upgrade.

`make verify` runs `hack/schema_compat.py`. It compares `values.schema.json` and `values.yaml` with the last release. That is the highest `v*` tag that is not newer than the chart version. It fails when:

- a key was removed;
- a type or enum got narrower;
- a key became required, or a map stopped accepting extra keys (`additionalProperties: false`);
- a default changed or was removed.

A key in the first column of a row passes, and so do the keys below it. The row counts only while its "Changed in" release is newer than the last release, or equals the chart version. After that release ships, the row stays here for readers but no longer exempts the key.

`upstream.manifestsRef` is not checked. It changes in every upstream bump, which is always a minor release with its own upgrade notes.

To add an entry, write one row: the key, the release that changes it, what changed and what to do.

The check does not cover `allOf`, `oneOf`/`anyOf`, `not`, `if`/`then`, `propertyNames`, `pattern`, `format`, length, `minimum`/`maximum`, item counts or `dependentRequired`. Do not rely on it for those. List such changes here by hand.

## Released golden values

`make verify` also renders each golden `values.yaml` from the last release with the current chart (`make golden-compat`). It fails if one no longer renders.

A `golden/<scenario>` row in the table below skips that scenario. Like a key row, it counts only until the release in "Changed in" ships. A removed or narrowed key also needs its own key row. For example:

```markdown
| `golden/<scenario>` | v0.5.0 | The `profiles[].groups` shape changed (#NNN). The v0.4.0 values no longer render. | Use `{name, role}` entries. |
```

## Entries

| Key | Changed in | What changed | What to do |
|---|---|---|---|
| `policy` | v0.1.0 | Removed. Keelson does not install Kyverno through v0.3 (ADR 0006, #114). | Remove `policy:` from your values. |
| `profiles[].groups` | v0.1.0 | Must now be a list of `{name, role}`. Before, any value was accepted by the schema and then rejected at render time (#66). | Nothing. No working values used it. |
| `database` | v0.1.0 | Accepts only `mode` and `external`. Before, it was a placeholder that accepted any key (#39). | Remove other keys under `database:`. |
