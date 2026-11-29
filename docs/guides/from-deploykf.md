# Move from deployKF to Keelson

This guide is for people who run deployKF today and want to try Keelson.
Keelson is a separate project with a different design. It is not a new version of deployKF.

`hack/deploykf-convert` turns part of your deployKF values into Keelson values.
It also lists what it could not convert, so you know what to do by hand.

> **What it converts today:** the domain and an external MySQL for Pipelines.
> It reports Dex connectors and profiles as "not converted yet": they come with
> [#171](https://github.com/abhishekpcnair/keelson/issues/171).
> An external S3 object store is reported, not converted, until
> [#38](https://github.com/abhishekpcnair/keelson/issues/38).

The deployKF key names follow deployKF's public docs at commit `0c48542` of
`github.com/deployKF/website`. deployKF's last release is v0.1.5.

## 1. Install side by side

Install Keelson on a new cluster, next to deployKF. Keelson does not support an in-place
migration. Keep deployKF running until you have checked Keelson.

## 2. Run the converter

You need Python 3 and PyYAML. Pass your deployKF values files in the order you gave them to deployKF:

```sh
hack/deploykf-convert -f deploykf-values.yaml -f deploykf-overrides.yaml -o keelson-values.yaml
```

The report goes to your terminal. The same items are `# TODO:` comments at the top of
`keelson-values.yaml`. Each line is one of these:

| Line | Meaning |
|---|---|
| `todo: ...` | Something you must do by hand, for example make a Secret. |
| `not converted: <key>: <reason>` | Keelson has no equivalent, or the value is not valid in Keelson. |
| `not converted yet (#171): <key>` | A later version of the converter handles it. |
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

Katib's MySQL (`kubeflow_tools.katib.mysql`) is reported. Keelson's Katib module uses upstream's
bundled database ([#167](https://github.com/abhishekpcnair/keelson/issues/167)).

**Embedded database and store.** If deployKF used its embedded MySQL or MinIO, the converter
can't move that data. Keelson starts with an empty bundled database and an empty SeaweedFS.
Your old runs, experiments and artifacts stay in deployKF. The converter adds a todo for each.

**Artifacts.** An external S3 store (`kubeflow_tools.pipelines.objectStore`) is reported with its host,
bucket and Secret name. Keelson keeps artifacts in its bundled SeaweedFS until
[#38](https://github.com/abhishekpcnair/keelson/issues/38). Old run artifacts stay in your S3 bucket.

## 7. Dex connectors and profiles

Not converted yet ([#171](https://github.com/abhishekpcnair/keelson/issues/171)).
Until then, write them by hand. See [Authentication](../configuration/authentication.md)
and [Profiles](../configuration/profiles.md).
