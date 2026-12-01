# Adopters

This page lists organisations and people who run Keelson.
It says where they run it (platform, Keelson version) and since when.

The list is empty today. Keelson is new, and we only list adopters who add themselves.

## Who runs Keelson

| Organisation or person | Platform | Keelson version | Since | Link |
|---|---|---|---|---|

## How to add your row

Only you can add your own row. The maintainer never adds one for you.

1. Fork the repository and edit this file.
2. Add one row to the table. Keep rows in alphabetical order.
3. Open a pull request with the title `docs: add <name> to ADOPTERS.md`.
4. Sign your commit with `git commit -s` (see [CONTRIBUTING.md](CONTRIBUTING.md#sign-off-dco)).

Fill in each column like this:

- **Organisation or person**: the name you want shown. A link to your website is fine.
- **Platform**: where Keelson runs, for example `AKS 1.34` or `Kind 0.33`.
- **Keelson version**: the chart version you run, for example `0.3.0`.
- **Since**: the month you started, for example `2026-12`.
- **Link**: optional. A blog post, a talk, or your "I installed Keelson" issue.

Here is an example row. It is not a real adopter:

```markdown
| Example Labs | AKS 1.34 | 0.3.0 | 2026-12 | [#123](https://github.com/abhishekpcnair/keelson/issues/123) |
```

Don't add personal email addresses, internal hostnames or anything secret.
You can remove or update your row at any time with another pull request.

## Report an install

You don't need to be listed here to help.
If you installed Keelson, open an issue with the
["I installed Keelson" template](https://github.com/abhishekpcnair/keelson/issues/new?template=installed.yml).
It asks for the platform, the Keelson version, the modules you turned on, and whether the install worked.

These reports tell us which platforms work outside the maintainer's own tests.
The maintainer copies each report that worked into the "Community-verified" table of the
verification ledger (`docs/verification.md`).
A community row has these columns:

| Platform | Keelson version | Modules | Verified by | Report |
|---|---|---|---|---|

- **Platform**: the Kubernetes distribution and version, for example `AKS 1.34`.
- **Keelson version**: the chart version, for example `0.3.0`.
- **Modules**: the modules that were enabled, for example `pipelines, workspaces`.
- **Verified by**: the GitHub handle of the person who reported it, without the `@`.
- **Report**: a link to their issue.

A community row is a report from a user. It is not an e2e run by the project, so it does not count towards a release.
