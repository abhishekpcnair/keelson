# Move from deployKF to Keelson

This guide is for people who run deployKF today and want to try Keelson.
Keelson is a separate project with a different design. It is not a new version of deployKF.

`hack/deploykf-convert` turns part of your deployKF values into Keelson values.
It also lists what it could not convert, so you know what to do by hand.
The converter is experimental: a best-effort tool that may change in any minor release.

It converts the domain, Dex connectors, profiles and an external MySQL for Pipelines.
An external S3 object store is reported, not converted, until
[#38](https://github.com/abhishekpcnair/keelson/issues/38).

The deployKF key names follow deployKF's public docs at commit `0c48542` of
`github.com/deployKF/website`. deployKF's last release is v0.1.5.

## 1. Install side by side

Install Keelson on a new cluster, next to deployKF. Keelson does not support an in-place
migration. Keep deployKF running until you have checked Keelson.

## 2. Run the converter

You need Python 3 and PyYAML. Pass your deployKF values files in the order you gave them to deployKF:

```sh
hack/deploykf-convert -f deploykf-values.yaml -f deploykf-overrides.yaml \
  --owner admin@corp.example -o keelson-values.yaml
```

`--owner` is the owner of every profile the converter writes. It is required when a profile converts.
See [Profiles](#8-profiles).

The report goes to your terminal. The same items are `# TODO:` comments at the top of
`keelson-values.yaml`. Each line is one of these:

| Line | Meaning |
|---|---|
| `todo: ...` | Something you must do by hand, for example make a Secret. |
| `not converted: <key>: <reason>` | Keelson has no equivalent, or the value is not valid in Keelson. |
| `not convertible yet (#38): <key>` | Keelson can't do this yet. |
| `not read: <key>` | The converter does not read this key. Check it yourself. |

The converter never copies a password, key or other secret. It prints key names and the values
it writes to the output. It also prints four values it does not write: the object store host,
bucket and Secret name, and the emails of static users.

Exit codes: `0` the file is written, `1` bad input or usage, `2` the file is written but fails the schema.

## 3. Check the output

If the Python package `jsonschema` is installed, the converter checks the output against
`charts/keelson/values.schema.json`. If it is not, render the chart yourself:

```sh
helm template keelson charts/keelson -f keelson-values.yaml > /dev/null
```

## 4. Domain

The converter copies `deploykf_core.deploykf_istio_gateway.gateway.hostname` to `domain`, in lowercase.

For example, this deployKF value:

```yaml
deploykf_core:
  deploykf_istio_gateway:
    gateway:
      hostname: kubeflow.example.com
```

becomes:

```yaml
domain: kubeflow.example.com
```

deployKF serves HTTPS by default. Keelson serves plain HTTP until you choose `tls.issuer`.
See [Domain and TLS](../configuration/domain-and-tls.md).

deployKF also serves tools on subdomains, such as Argo Server and MinIO. Keelson uses one hostname,
so those subdomains have no Keelson equivalent. Ports other than 80 and 443 are reported.

## 5. Static users

deployKF `staticPasswords` are reported by email. Keelson has only upstream's
`user@example.com`, for Kind and dev. Set up a real login (an OIDC connector) for other users.

## 6. Pipelines database and artifacts

> **Not yet verified end to end.** No one has moved a real deployKF database to Keelson yet.

When `kubeflow_tools.pipelines.mysql.useExternal` is `true`, the converter writes
`database.mode: external`. It copies the host, the port and the Secret name and key names.
Inline user names and passwords are never copied: the converter tells you to make a Secret instead.

For example:

```yaml
kubeflow_tools:
  pipelines:
    mysqlDatabases:
      pipelinesDatabase: kfp_pipelines
    mysql:
      useExternal: true
      host: mysql.example.com
      auth:
        existingSecret: kfp-mysql
```

becomes:

```yaml
database:
  mode: external
  external:
    host: mysql.example.com
    secretRef:
      name: kfp-mysql
    databases:
      pipeline: kfp_pipelines
```

Make the Secret in namespace `kubeflow` on the new cluster. It holds the MySQL user name and password.
See [Pipelines](../modules/pipelines.md) for the keys.

Never point both installs at the same databases. Copy them first:

1. Stop new pipeline runs in deployKF.
2. Copy each Pipelines database into a new database with `mysqldump`.
3. Set `database.external.databases` to the new names.

Keelson runs Kubeflow Pipelines 2.18.0. Its API server may change the database schema when it starts.
That is one more reason to use a copy.

If you did not set `mysqlDatabases` in deployKF, the converter can't know the names deployKF used.
It adds a todo. Look up the real names on your MySQL server.

Katib's MySQL (`kubeflow_tools.katib.mysql`) is reported as not converted. Keelson's Katib module can use
the external server: set `database.external.katib.enabled` (see
[Katib on external MySQL](../modules/katib.md#external-mysql)). The converter does not set it for you.

**Embedded database and store.** If deployKF used its embedded MySQL or MinIO, the converter
can't move that data. Keelson starts with an empty bundled database and an empty SeaweedFS.
Your old runs, experiments and artifacts stay in deployKF. The converter adds a todo for each.

**Artifacts.** An external S3 store (`kubeflow_tools.pipelines.objectStore`) is reported with its host,
bucket and Secret name. Keelson keeps artifacts in its bundled SeaweedFS until
[#38](https://github.com/abhishekpcnair/keelson/issues/38). Old run artifacts stay in your S3 bucket.

## 7. Dex connectors

The converter reads `deploykf_core.deploykf_auth.dex.connectors` and writes `auth.dex.connectors`.
It converts three types: `oidc`, `microsoft` and `github`. It copies only the keys Keelson has a field for:

| deployKF `config` key | Keelson key |
|---|---|
| oidc: `issuer`, `scopes`, `claimMapping.groups` | `issuer`, `scopes`, `groupsClaim` |
| microsoft: `tenant`, `onlySecurityGroups`, `groupNameFormat`, `emailToLowercase` | the same names |
| microsoft: `groups` with `useGroupsAsWhitelist: true` | `allowedGroups` |
| github: `orgs`, `teamNameField`, `useLoginAsID` | the same names |
| github: `hostName` | `enterprise.hostName` |

For example:

```yaml
deploykf_core:
  deploykf_auth:
    dex:
      connectors:
        - type: oidc
          id: corp-sso
          name: Corp SSO
          config:
            issuer: https://idp.example.com/realms/corp
            scopes: [openid, profile, email, groups]
            insecureEnableGroups: true
            clientSecret: "..."
```

becomes:

```yaml
auth:
  dex:
    connectors:
      - type: oidc
        id: corp-sso
        name: Corp SSO
        issuer: https://idp.example.com/realms/corp
        scopes: [openid, profile, email, groups]
        secretRef:
          name: dex-corp-sso
```

**Make the Secrets.** Not yet verified end to end.
The converter never copies `clientID` or `clientSecret`. Each connector gets a Secret named `dex-<id>`
in namespace `auth` (not `deploykf-auth`). The report gives the `kubectl` command to make it.
For the ids `oidc-client` and `passwords`, the Secret is `dex-connector-<id>`, because
`dex-oidc-client` and `dex-passwords` are upstream's own Secrets. The id itself is not changed.

**Dex defaults are kept.** When a key is not set, deployKF used Dex's default. Keelson's own default
can differ, so the converter writes Dex's default: oidc `scopes: [openid, profile, email]`,
microsoft `emailToLowercase: false` and github `teamNameField: name`. If you turn on
`emailToLowercase`, write profile emails in lowercase: Kubeflow compares emails with case.

`redirectURI` is not copied: Keelson sets it from `domain`. If your hostname did not convert,
the report says to set `domain`, because connectors need it.

These are reported and not converted:

- `ldap`, `google`, `saml` and other types. Keelson has no such connector.
- A connector whose config is in a Secret (`configExistingSecret`). The converter can't read it.
- An id that is not lowercase letters, digits and `-`. The converter does not rename it.
- A microsoft `tenant` of `common`, `consumers` or `organizations`. Keelson rejects these: any account could log in.
- A github connector without `orgs`. Keelson requires orgs.
- Any other `config` key, such as `getUserInfo`. Keelson has no field for it.
- An oidc `insecureEnableGroups` that is `false` or not set. Keelson always takes groups from the ID token.
- A github `rootCA` (a file path). The report asks you to make a CA Secret and set `enterprise.rootCASecretRef`.

The converter does not set `environment`. For production, also set `environment: production`,
`auth.oidcClient.secretRef` and `auth.cookie.secretRef`, and turn off the static user
with `auth.staticUsers.enabled: false`. See [Authentication](../configuration/authentication.md).

## 8. Profiles

> **Not yet verified end to end.** The converted profiles have not yet run on a cluster.

The converter reads `deploykf_core.deploykf_profiles_generator` and writes `profiles`.
deployKF groups here are lists of users in your values, not groups from your identity provider.
So the converter expands each member to emails:

| deployKF member | Keelson |
|---|---|
| `user` with `access.role: edit` | that user's email in `contributors` |
| `user` with `access.role: view` | that user's email in `viewers` |
| `group` | the emails of the group's users, with the member's role |
| no `access.role` | `viewers`, and a report line |

For example, with `--owner admin@corp.example`:

```yaml
deploykf_core:
  deploykf_profiles_generator:
    users: [{id: alice, email: alice@example.com}, {id: bob, email: bob@example.com}]
    groups: [{id: readers, users: [bob]}]
    profiles:
      - name: team-1
        members:
          - {user: alice, access: {role: edit}}
          - {group: readers, access: {role: view}}
```

becomes:

```yaml
profiles:
  - name: team-1
    owner: admin@corp.example
    contributors:
      - alice@example.com
    viewers:
      - bob@example.com
```

**The owner.** deployKF's default profile owner, `admin@example.com`, is not a person.
In Keelson the owner is a real login with admin access to the profile. Pass it with `--owner`.
Any `owner` key in your deployKF profiles is reported and not used.

**People listed twice.** Emails are compared without case. A person keeps the strongest role:
owner, then edit, then view. Each merge is reported.

**Not converted:**

- `notebooksAccess: false`. Keelson has no equivalent: the person gets the role's full access.
- `plugins`, `tools`, `resourceQuota` and every `profileDefaults` key.
- An unknown user or group id, an empty group, or an email or profile name Keelson would reject (skipped).
  Keelson rejects system namespaces (such as `kubeflow`, `auth`, `argocd` and `kube-*`) and a name used twice.
- A second email that gives the same KFAM binding name as the first, such as `a.b@example.com`
  and `a-b@example.com` with one role (skipped).

If your identity provider sends groups, you can give a whole group access with `profiles[].groups`.
The converter does not do this for you. See [Profiles](../configuration/profiles.md).
