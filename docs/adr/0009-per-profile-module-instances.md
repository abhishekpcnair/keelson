# ADR 0009: Per-profile module instances

- Status: accepted
- Date: 2026-11-29
- Decided by the Advisor under the owner's delegation (advisor decision 2026-11-29, item 10; issue #161).

## Context
The engine renders one Application per module. MLflow (#161) is different: each team needs its own tracking server, in its own profile namespace, with its own data. One shared server would mix every team's runs and give every user the same access.

The profile namespaces come from `profiles[]` (ADR 0004). So the natural unit is "one copy of a module for each profile that asks for it".

## Decision
1. A module may set `instances: {from: profiles, enabledBy: <dotted path>}`. Only `profiles` is allowed. Each `profiles[]` item where the path is `true` is one instance. For MLflow the path is `mlflow.enabled`.
2. Each instance is one Application named `<module>-<item.name>`, with the labels `keelson.io/module: <module>` and `keelson.io/instance: <item.name>`. Its destination is the namespace `<item.name>`. All instances share the module's wave and `dependsOn`. Such a module has no `namespace` or `namespaces` field.
3. The module counts as enabled (for `dependsOn` and the AppProject) only when `modules.<name>.enabled` is on and at least one instance exists. With zero instances, it renders nothing. If a profile opts in while the module is off, the render fails and names both.
4. There is no `CreateNamespace`. The profile controller owns the namespace. The first sync retries until the namespace exists (the retry budget of ADR 0004 point 9).
5. Translations get the instance item. They return `values` for `helm` modules and `patches` for `kustomize` modules.
6. `advanced.modules.<name>.appSpecOverride` applies to every instance. It can't override `source`.
7. Removing an opt-in removes the Application. Keelson Applications have no resources finalizer, so the workload, the PVC and the data are **left in place**. Delete them by hand. The VirtualService of `keelson-mlflow` follows the same rule: while another profile opts in, `keelson-mlflow` prunes it; when the last profile opts out, `keelson-mlflow` is deleted and the VirtualService is left in place too, so the old server stays reachable until it is deleted.
8. Name limit: `<module>-` plus a 63-character profile name is at most 70 characters for `mlflow`. That is within the Application name limit (253). Labels use the profile name only (at most 63).
9. **Exception to ADR 0008 (add-ons are opt-in; ADR 0008 lands with v0.2, advisor decision item 9).** A module with `instances` may be `defaultEnabled: true`. Its opt-in is the per-item flag, and with zero instances it renders nothing, so an upgrade adds no Application. That is what ADR 0008 protects. `modules.<name>.enabled: false` stays as a kill switch. The golden scenarios check it: every scenario without an opt-in renders exactly what it did before, including the AppProject `sourceRepos` and `destinations`.

### Alternatives considered
- **An ApplicationSet with a List generator.** Rejected: a second controller to run and trust, and no golden diff of the generated Applications (as in ADR 0004 D2).
- **One Application with many sources.** Rejected: one shared sync and health state for every team. One team's broken server would mark all of them degraded.
- **A `keelson` component that re-templates MLflow.** Rejected: hard rule 1 (wrap, don't copy).

## Consequences (including the effect on upstream bumps)
- The engine expands an instance module into one entry per instance (`keelson.enabledModules`). `keelson.defaultAppSpec`, `keelson.sourceRepos` and `keelson.destinationNamespaces` use each entry's own name and namespace.
- A Kubeflow bump does not change instance modules. A chart bump changes every instance at once, because they share the module's pinned version.
- Data stays when an opt-in goes away (point 7). The module docs say how to delete or keep the PVC.
- A later per-profile module (for example a Model Registry per profile) can reuse `instances` if its upstream source has no cluster-wide objects that would collide.
