# ArgoCD single sign-on

This recipe lets people log in to ArgoCD with the same identity provider (IdP) that Kubeflow uses.
ArgoCD talks to the IdP directly. It does not go through Keelson's Dex.

> **Not yet verified end to end.** The keys below come from the ArgoCD v3.6.2 documentation, and the
> RBAC example passes `argocd admin settings rbac validate` (v3.6.2). No one has logged in to ArgoCD
> through a real IdP with this recipe yet. If something differs, open an issue.

Keelson writes nothing here. The chart never changes `argocd-cm`, `argocd-rbac-cm` or `argocd-secret`.
You apply every step yourself.

## Why not Keelson's Dex

Keelson's Dex runs as one of the Applications that ArgoCD syncs. If ArgoCD logged in through it, a
broken Dex would lock you out of the tool that repairs Dex. Pointing ArgoCD at the IdP itself avoids
that loop. (Reusing Keelson's Dex would also need a second Dex client, which is a chart change.)

## Before you start

You need:
- ArgoCD v3.6.2 or newer ([support matrix](../support-matrix.md)), reachable at an HTTPS URL, for example
  `https://argocd.example.com`.
- The IdP that your Dex connector uses (`auth.dex.connectors` in your Keelson values), and the right to
  register a new app in it. This recipe covers connectors with `type: oidc` and `type: microsoft`. For
  `type: github`, see [GitHub connectors](#github-connectors).
- `kubectl` access to the `argocd` namespace.

Keep the local `admin` login working until the last step. See [Do not lock yourself out](#do-not-lock-yourself-out).

## 1. Register ArgoCD in your IdP

Register a **new** app (client) for ArgoCD. Do not reuse Dex's client: it has another redirect URI and
its own secret.

- Redirect URI: `https://argocd.example.com/auth/callback`
- For `argocd login --sso`, also: `http://localhost:8085/auth/callback`
- Scopes: `openid profile email`, plus `groups` if your IdP has it

With Entra ID:
- Platform **Web** for the first URI, **Mobile and desktop applications** for the localhost one.
- Under **Token configuration**, add a groups claim and choose **Groups assigned to the application**.
  Entra then sends group **object IDs**, not names.
- Grant the Microsoft Graph permission `User.Read`.
- Under **Enterprise applications** > *your app* > **Users and groups**, assign the groups you map in
  step 4. With `ApplicationGroup`, Entra sends only assigned groups. If you skip this, the groups
  claim is empty: users can log in but see nothing.

## 2. Store the client secret

Put the secret in its own Secret in `argocd`. ArgoCD reads a Secret other than `argocd-secret` only when
it has the label `app.kubernetes.io/part-of: argocd`.

```sh
kubectl -n argocd create secret generic argocd-sso \
  --from-literal=clientSecret=<client-secret>
kubectl -n argocd label secret argocd-sso app.kubernetes.io/part-of=argocd
```

`oidc.config` refers to it as `$argocd-sso:clientSecret`.

## 3. Configure `argocd-cm`

Use the issuer of your Dex connector. For a Keelson connector with `type: oidc` and
`issuer: https://idp.example.com/realms/corp`:

```yaml
# argocd-sso-cm.yaml
data:
  url: https://argocd.example.com
  oidc.config: |
    name: Corp SSO
    issuer: https://idp.example.com/realms/corp
    clientID: argocd
    clientSecret: $argocd-sso:clientSecret
    requestedScopes: ["openid", "profile", "email", "groups"]
```

Remove `"groups"` from `requestedScopes` if your IdP rejects it, as you would in the Dex connector's `scopes`.

```sh
kubectl -n argocd patch configmap argocd-cm --type merge --patch-file argocd-sso-cm.yaml
```

`url` must be the external URL of ArgoCD. Without it, the redirect URI does not match.

If `argocd-cm` and `argocd-rbac-cm` are managed in Git (a self-managed ArgoCD, or Helm values), put
these keys there instead. Otherwise self-heal or the next upgrade reverts the patch.

For a Keelson connector with `type: microsoft`, use the Entra issuer for the same tenant. Use the
tenant ID (a GUID) here, even if `tenant` in your Keelson values is a domain:

```yaml
  oidc.config: |
    name: Entra ID
    issuer: https://login.microsoftonline.com/00000000-0000-0000-0000-000000000000/v2.0
    clientID: <application-client-id>
    clientSecret: $argocd-sso:clientSecret
    requestedIDTokenClaims:
      groups:
        essential: true
        value: "ApplicationGroup"
    requestedScopes: ["openid", "profile", "email"]
```

This follows ArgoCD's [Microsoft page](https://github.com/argoproj/argo-cd/blob/v3.6.2/docs/operator-manual/user-management/microsoft.md).
It leaves `groups` out of `requestedScopes`.

Entra puts at most 200 groups in a token. A user in more than 200 groups gets no groups claim, which
looks the same as a missing assignment. ArgoCD's Microsoft page describes
`azure.enableUserGroupOverageClaim` for that case.

### GitHub connectors

GitHub is not an OIDC issuer, so `oidc.config` can't point at it. Use the Dex that ArgoCD bundles
instead: a `github` connector in `dex.config` in `argocd-cm`, as on ArgoCD's
[user management page](https://github.com/argoproj/argo-cd/blob/v3.6.2/docs/operator-manual/user-management/index.md#dex).
That Dex is part of ArgoCD, not one of the Applications Keelson syncs, so the lock-out reason above
does not apply. This recipe does not cover the steps.

## 4. Map groups to roles in `argocd-rbac-cm`

ArgoCD reads groups from the `groups` claim by default (`scopes: '[groups]'`).
This example gives one group full admin rights and lets another view and sync Keelson's Applications:

```yaml
# argocd-sso-rbac.yaml
data:
  policy.csv: |
    p, role:keelson-operator, applications, get, keelson/*, allow
    p, role:keelson-operator, applications, sync, keelson/*, allow
    p, role:keelson-operator, applications, get, default/keelson, allow
    g, platform-admins, role:admin
    g, kubeflow-ops, role:keelson-operator
```

```sh
kubectl -n argocd patch configmap argocd-rbac-cm --type merge --patch-file argocd-sso-rbac.yaml
```

- `keelson/*` is every Application in the `keelson` AppProject (`argocd.project`).
  `default/keelson` is the root Application from [ArgoCD setup](../argocd.md).
- `kubeflow-ops` can view the root Application but not sync it. `sync` on it would also allow
  `argocd app sync --revision`, which can move every module to another revision of your Keelson repo.
  Leave root syncs to `platform-admins`.
- With Entra ID, write the group **object ID** in place of the name, in quotes:
  `g, "84ce98d1-e359-4f3b-85af-985b458de3c6", role:admin`.
- There is no `policy.default` here. A user in neither group can log in but sees nothing.
- The patch replaces `policy.csv`. If you already have one, merge the lines by hand.

Check the policy before you apply it. The command reads only the file, but it still needs a
current `kubectl` context. It warns `user defined roles not found in policies: role:admin`; that is
fine, because `role:admin` is built in.

```sh
argocd admin settings rbac validate --policy-file argocd-sso-rbac.yaml
argocd admin settings rbac can kubeflow-ops sync applications 'keelson/dex' \
  --policy-file argocd-sso-rbac.yaml   # prints Yes
argocd admin settings rbac can kubeflow-ops delete applications 'keelson/dex' \
  --policy-file argocd-sso-rbac.yaml   # prints No
```

## 5. Log in

ArgoCD reloads these ConfigMaps on its own. Open `https://argocd.example.com` and choose the SSO
button, or:

```sh
argocd login argocd.example.com --sso
```

Check that a member of `platform-admins` can sync the root Application, and that a member of
`kubeflow-ops` can sync `keelson/dex` but not delete it.

## Do not lock yourself out

- Keep the local `admin` account until an SSO admin has logged in and synced something. Do not set
  `admin.enabled: "false"` before that.
- Store the admin password somewhere outside the cluster.
- `kubectl` does not go through ArgoCD. If SSO breaks, fix or remove `oidc.config` with
  `kubectl -n argocd edit configmap argocd-cm`.
- Kubeflow and ArgoCD now share the IdP. An IdP outage blocks both, but an outage of Keelson's Dex
  does not block ArgoCD.
