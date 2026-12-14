# Third-Party License Notices

Krkn is licensed under the Apache License 2.0 (see [LICENSE](LICENSE)).

This file documents third-party dependencies that carry licenses with terms
beyond simple permissive licenses, and explains why their use is compatible
with Krkn's licensing. It is intended for license-compliance reviewers and
license-scanning tools (e.g. FOSSA).

## LGPL dependencies

Krkn depends on the following libraries licensed under the
[GNU Lesser General Public License](https://www.gnu.org/licenses/lgpl.html):

| Package      | License (declared) | Used for                                        | Review status        |
| ------------ | ------------------ | ----------------------------------------------- | -------------------- |
| `paramiko`   | LGPL-2.1           | SSH connectivity for node scenario checks       | Reviewed, accepted   |
| `python-ipmi`| LGPL-2.1-or-later  | Out-of-band IPMI control for bare-metal nodes   | Reviewed, accepted   |

### Why this is compatible with Apache-2.0

LGPL Section 6 explicitly permits using an unmodified LGPL library from a
work licensed under other terms, provided that:

1. **The library remains unmodified.** Krkn consumes these packages
   unmodified, resolved from PyPI via [requirements.txt](requirements.txt).
   Nothing is vendored, forked, or statically combined into a single
   executable work. Any future modifications to these libraries must be
   published under the LGPL.
2. **Users can relink.** Because Krkn is plain Python, users are free to
   install a different version of these libraries alongside Krkn at any
   time, or to replace them entirely.
3. **Reverse engineering for debugging and relinking is permitted.** Krkn's
   Apache-2.0 license and open source distribution impose no terms that
   would prohibit this.

### Obligations for redistributors

If you redistribute Krkn (e.g. as a container image), you must continue to
make the LGPL license terms of these packages available to recipients. The
container images published by the krkn-chaos project include the license
text of installed Python packages where upstream provides one. The exact
dependency versions resolved and installed in a published container image
are recorded in the CycloneDX SBOM attestations attached to that image in
Quay (see `.github/workflows/generate-image-sbom.yml`). The `sbom.json`
asset attached to each GitHub release is generated from the source checkout
and reflects the declared dependency constraints in `requirements.txt`
(e.g. `paramiko>=3.5.1`), not the resolved versions — use the image
attestations to identify what a specific container actually ships.

## Scanning-tool notes

License scanners that flag `paramiko` (LGPL-2.1) or `python-ipmi`
(LGPL-2.1-or-later) against Krkn's Apache-2.0 license: these are **true
positives that have been reviewed and accepted** for the reasons above.
Please mark the finding as reviewed rather than overriding the detected
license.
