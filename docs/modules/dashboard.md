# Dashboard module

The `dashboard` module installs the Kubeflow central dashboard and the pieces it needs.
It is on by default.

| | |
|---|---|
| Upstream path | `applications/dashboard/overlays/istio` (`kubeflow/manifests` `26.10.0`) |
| Wave | `0` |
| Namespace | `kubeflow` (plus cluster-scoped CRDs, RBAC and a webhook) |
| Depends on | cert-manager-kubeflow, istio, kubeflow-namespace, kubeflow-roles, kubeflow-istio-resources, oauth2-proxy |
| Images | `ghcr.io/kubeflow/dashboard/*:v2.0.1` (upstream; Keelson sets none) |

## What it installs

- **Central dashboard**: the Kubeflow UI, at `/` behind oauth2-proxy (`VirtualService dashboard`).
- **PodDefaults webhook**: injects `PodDefault` settings into pods in profile namespaces.
- **Profile controller** with **KFAM** (access management): turns `Profile` resources into namespaces.
  It uses upstream's `kubeflow-pss` overlay, which sets Pod Security labels on profile namespaces.

## Turn it off

```yaml
modules:
  dashboard:
    enabled: false
```

## Why the webhook `caBundle` is ignored

Upstream ships the PodDefaults `MutatingWebhookConfiguration` with `caBundle: ""`. cert-manager's
cainjector fills it in. Without help, ArgoCD's self-heal would reset it to `""`, and every pod in
every profile namespace would be rejected (the webhook has `failurePolicy: Fail`).

So the module declares `ignoreDifferences` for `.webhooks[].clientConfig.caBundle`, and the
Application gets `RespectIgnoreDifferences=true`. No upstream manifest is patched.
`appSpecOverride` can add more `ignoreDifferences`, but can't remove this one.

## Aggregated ClusterRoles

Two ClusterRoles, `poddefaults-webhook-kubeflow-poddefaults-admin` and `-edit`, ship with `aggregationRule` and `rules: []`. Kubernetes fills `rules` at runtime. Without help, the `dashboard` Application stays `OutOfSync` for ever, and the e2e wait times out. The module ignores `/rules` on these two roles. It lists them by name, so drift on the other roles still shows.

## Menu links

By default the dashboard uses upstream's menu, unchanged. The `dashboard` block changes it (#216):

```yaml
dashboard:
  hideDisabledModules: true   # hide the entries of modules that are off
  externalLinks:              # extra links; they open in a new tab
    - text: ArgoCD
      link: https://argocd.example.com
```

- `hideDisabledModules` hides the Workspaces, Katib, KServe Endpoints, Model Registry and Pipelines
  links when Keelson renders no Application for that module. Documentation links stay.
- `externalLinks` takes up to 20 links: `text`, an `http(s)` `link` (no user or password; `{ns}`
  becomes the selected namespace) and an optional iron-icon name in `icon`. Keelson does not know
  your ArgoCD URL, so there is no default link.
- The block needs the `dashboard` module on.

The menu is one JSON string in ConfigMap `dashboard-config`, so Keelson keeps a copy of upstream's
(`restated/dashboard-links.yaml`, ADR 0004) and replaces the string only when you opt in.
`make verify` fails when upstream changes its menu. Not yet verified end to end: run
`make e2e MODULES=dashboard-links`.

## Users and namespaces

`profileNamespaceLabels` adds labels to every profile namespace. See [Profile namespaces](../configuration/profile-namespaces.md).

A user who logs in has no namespace until a `Profile` exists for them. Keelson creates profiles from
`profiles` in values ([#9](https://github.com/abhishekpcnair/keelson/issues/9)). It doesn't use upstream's `common/user-namespace`.

## Smoke test

`tests/e2e/dashboard.py` logs in through Dex with upstream's test helper, then checks that:
- `/` and `/api/workgroup/env-info` work (the latter returns the logged-in user);
- the webhook `caBundle` survives a hard refresh and the Application stays `Synced`;
- `/api/dashboard-links` returns the menu in the live ConfigMap `dashboard-config`, compared as parsed
  JSON: the `dashboard` Application's patch when it has one, else upstream's menu (#216).
