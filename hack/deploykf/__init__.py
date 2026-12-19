# SPDX-License-Identifier: Apache-2.0
"""Convert deployKF values into Keelson values. hack/deploykf-convert runs cli.main().

Key names follow deployKF's public docs (github.com/deployKF/website at 0c48542);
no deployKF code or sample values are used.

Modules: common (shared constants and helpers), domain, auth, profiles, database, storage
(one part of the values each), convert (runs the parts and reports unread keys) and cli.
Import rule: a part imports only from .common, never from another part. A constant moves
to common only when two parts use it. hack/test_deploykf_package.py checks this.
"""
