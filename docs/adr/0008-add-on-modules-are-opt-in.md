# ADR 0008: Add-on modules are opt-in

- Status: accepted
- Date: 2026-11-29
- Decided by: the Advisor, under the owner's delegation (#73, item 9). Issue: #156.

## Context
Principle 6 (design §4) says defaults match upstream's `example/kustomization.yaml`.
That example also turns on Knative Serving, the cluster-local gateway, KServe, the KServe models web app, Katib and Trainer.
Keelson v0.1 shipped without them.

If these modules were on by default:
- an upgrade from v0.1 would add six Applications that nobody asked for;
- a Kind cluster could not hold them all. Upstream's resource table lists 1450m CPU and 1038Mi of memory for Knative alone (upstream `README.md`).

## Decision
This ADR covers modules added after v0.1 that upstream's example enables.
Today these are the six modules the Advisor scoped for v0.2 (#73, item 9), and the Spark Operator (#206):

| Module | Wave (planned; set by each module's issue) |
|---|---|
| `cluster-local-gateway` | 29 |
| `knative-serving` | 30 |
| `kserve` | 40 |
| `kserve-ui` | 45 |
| `katib` | 40 |
| `trainer` | 40 |
| `spark-operator` | 40, added under #206 |

- Each has `defaultEnabled: false`. You turn it on with `modules.<name>.enabled: true`.
- This departs from principle 6 on purpose. Principle 6 allows a departure with a documented decision, and this ADR is that decision.
- The engine does not change. Dependencies stay explicit: if you turn on an add-on without a module it needs, the render fails and names the missing module.
- Each add-on has its own golden scenario and its own e2e scope. e2e runs one add-on at a time, never all together.

Example:

```yaml
modules:
  knative-serving: {enabled: true}
  cluster-local-gateway: {enabled: true}
```

## Consequences (including the effect on upstream bumps)
- An upgrade from v0.1 adds no Applications. Existing golden snapshots do not change.
- Users write a few lines of values per add-on.
- Upstream bumps: `make namespaces` builds every module file, enabled or not. `make kustomize-check` covers add-ons through their golden scenarios.
- Closed by #165: the release image list and the SBOM render `hack/release-values.yaml`, which turns on every module.
- Opt-in modules can keep upstream defaults that ignore Keelson intent until a translation exists, for example Knative `config-domain` (#164).
