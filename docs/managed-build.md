# Building and operating a managed installation

Use this path to evaluate a versioned, administrator-owned installation on Ubuntu 26.04 x86-64-v3 with system Python 3.14. The [personal installer](../README.md#install-on-ubuntu) remains available. A managed build always needs an administrator [policy](deployment.md). Use a fresh test account with synthetic data. A per-user launcher or desktop entry can take precedence over a system one. Keep personal and managed installations out of the same login.

The build scripts create an **unsigned** directory. The operator reviews the input locks, source, build, model terms and inventory. A separate release authority signs the manifest. The installer requires both that signature and the complete manifest digest independently approved for the target machines. No Codi signing key ships with the application.

## 1. Prepare the build

Start from a clean, reviewed checkout. Record the exact source revision, base OS image, build environment and tool versions. Keep sources, build logs, hashes and review records with the release. Use separate build and signing accounts. Restrict everything the build account can read or change. Do not give the builder production credentials.

- Use the [Ubuntu dependencies](../README.md#install-on-ubuntu) plus `python3-pip` and `dpkg-dev`. Include `gnupg`, `gpgv`, `bubblewrap`, `desktop-file-utils`, `xvfb` and `x11-utils` in the test image. The normal managed build uses system Python and pip. The optional Parakeet converter also uses uv.
- The test build with Parakeet used about 4.6 GiB for the runtime and 4.8 GiB for each assembled version. Plan for input caches, compilation, a test copy, staging and rollback. Use at least 35 GiB of free scratch space for a full build and test cycle.
- The target still needs the compatible system Python and GTK stack including GI, Cairo and VTE, X11, the PulseAudio interface, a Vulkan loader and normal Ubuntu runtime libraries. GPU inference also needs a working driver. An operator should inventory the OS separately. Provision optional SSH and assistant clients separately if the policy permits them.

Collect inputs on the connected builder as a regular user. Run from the root of the reviewed checkout.

```bash
umask 077
work=$(mktemp -d "$HOME/codi-build.XXXXXXXX")
/usr/bin/python3 -I -B tools/offline.py fetch "$work/inputs"
```

This uses [model and source hashes](../tools/artifacts.json), [Ubuntu package versions and hashes](../tools/ubuntu-26.04.json) and a [Python lock](../tools/runtime-requirements.txt) with binary wheels and [hash checking](https://pip.pypa.io/en/stable/topics/secure-installs/). If a locked version has disappeared, use the organization's verified mirror or review and test a lock update. Never disable verification to complete a build. The lock includes prebuilt components such as llama.cpp. The host compiler, standard libraries and base image also affect the result.

Optional English meeting recognition requires a [verified local conversion](../README.md#optional-english-meeting-recognition). Place `parakeet-tdt-0.6b-v2.q8_0.gguf` in `inputs/files/` and add `--parakeet` to the build command. The build checks the converted model's SHA-256. Omit both steps for Whisper-only meeting transcription.

## 2. Build and check offline

Transfer the checkout and verified inputs to a clean builder with networking disabled externally. Mount both read-only. Set `work` to the path containing `inputs` with room for new output directories. The commands below do not change the system installation.

```bash
/usr/bin/python3 -I -B tools/offline.py build "$work/inputs" \
  --output "$work/runtime"
/usr/bin/python3 -I -B tools/release.py --runtime "$work/runtime" \
  --inputs "$work/inputs" --output "$work/release"
sha256sum "$work/release/manifest.json"
CODI_TEST_GUI=1 CODI_TEST_DISK="$work" bash tests/check-managed.sh "$work/release"
```

Build and assemble on the same approved image. Use a new output name for each run. The native receipt checks the compiler version, CMake version, recipe and engine hashes again during assembly. A receipt records what the builder produced. It cannot attest to the builder's integrity. Compare a second independent build before signing.

Check the following files in the assembled directory.

| File | What to review |
| --- | --- |
| `manifest.json` | Version and platform, every payload path, size and SHA-256. The manifest and detached signature sit outside the inventory. |
| `inputs/native.json` | Native input recipe and hashes of engine outputs before selection for packaging. |
| `inputs/build.json` | Build script hashes, Python version, actual wheels, hashes and external requirements. |
| `inputs/artifacts.json`, `inputs/ubuntu-26.04.json` and `inputs/runtime-requirements.txt` | Pinned build inputs. Keep the Parakeet conversion record separately when included. |
| `sbom.cdx.json` | [CycloneDX 1.6](https://cyclonedx.org/docs/1.6/json/) inventory of the installed wheels, models, executables and native engine libraries. It omits the base OS, optional assistant services and some transitive or statically linked code. |

Run dependency, model, source, licensing and vulnerability review against the approved build. Keep the corresponding sources and required notices. Software and model terms vary. Do not assume approval for redistribution. See the [validation notes](validation.md) for what the test actually exercises.

## 3. Establish trust before staging

Sign exactly the reviewed `manifest.json` on a separate signing system. For example, with `release` set to the reviewed directory and `fingerprint` to the approved release key fingerprint, a release authority could run the following.

```bash
gpg --local-user "$fingerprint" --detach-sign \
  --output "$release/manifest.sig" "$release/manifest.json"
```

Keep the private key out of the package, build account and endpoints. Distribute the approved manifest SHA-256 through an independent authenticated change record. Do not copy a digest from the installation media into the approval field.

Use your normal trusted administrator provisioning channel to install the following **independently of the delivered release**.

| Root-owned path | Contents |
| --- | --- |
| `/usr/local/libexec/codi-voice/codi_admin.py` | Reviewed copy of [the administrator tool](../tools/codi_admin.py). |
| `/usr/local/libexec/codi-voice/policy_schema.py` | Matching independently reviewed [policy validator](../codi_voice/policy_schema.py). The installer checks its digest against the selected version before activation. |
| `/etc/codi-voice/releases.gpg` | Dedicated, reviewed binary OpenPGP public keyring. Use an export of explicitly authorized keys only. |
| `/etc/codi-voice/policy.json` | Approved [policy](deployment.md) validated before deployment. Use mode 0644 and make its parent directory 0755. |

Use regular files and real directories. Make the entire chain root-owned without group or other write permission. Verify key fingerprints independently. [GnuPG's gpgv](https://www.gnupg.org/documentation/manuals/gnupg/gpgv.html) trusts the keys in its keyring and does not check expiration or revocation. The operator must remove obsolete keys, manage allowed algorithms and validity periods, withdraw affected digests and reapprove rollback versions as appropriate. Keep a tested recovery plan for unavailable or withdrawn keys.

## 4. Stage, switch and verify

On a canary machine, use a trusted administrative session. Set `release` to the signed directory and `approved` to the separately approved 64-character lowercase SHA-256. Use a trusted local filesystem. The helper copies the declared regular files only. It does not extract archives, invoke package managers or run staged code as root.

```bash
admin=/usr/local/libexec/codi-voice/codi_admin.py
/usr/bin/python3 -I -B -S "$admin" stage "$release" "$approved"
/usr/bin/python3 -I -B -S "$admin" verify "$approved"
/usr/bin/python3 -I -B -S "$admin" activate "$approved"
/usr/bin/python3 -I -B -S "$admin" verify
```

Staging creates `/opt/codi-voice/releases/DIGEST`. Activation rechecks the signature, inventory and installed policy before atomically switching `/opt/codi-voice/current`. The helper refuses to overwrite unrelated launcher or desktop files. Close old sessions before switching. An already running process continues to use its loaded version and policy.

As a regular test user, check the desktop entry and launch the absolute system path.

```bash
/usr/local/bin/codi-voice --version
/usr/local/bin/codi-voice --policy
/usr/local/bin/codi-voice --doctor
/usr/local/bin/codi-voice
```

Check the intended profile, allowed and refused actions, recovery, identity, device routing, support procedures and any external network controls before extending the rollout. The launcher uses [Python isolated mode](https://docs.python.org/3.14/using/cmdline.html) with a selected application, wheel and system bindings path. The approved GUI, OS libraries, desktop session, account and any external clients still need independent controls.

## Recovery

- If staging fails, fix the cause and retry with a new verified copy. A failed integrity check should trigger investigation. Do not edit an installed release. `verify` without a digest checks the current installed payload. Schedule integrity monitoring separately. A normal application start does not rehash gigabytes of data.
- To roll back, close the app and check that the previous digest, signature and compatible policy are still approved. Reprovision the matching trusted validator if it changed. Use `activate` with the previously staged digest, then `verify`, the regular-user checks and a functional test.
- Application rollback leaves each user's files alone. It cannot reverse database migrations, restore removed data or revoke work already sent to an agent. Test data-format compatibility and independently protected restore procedures before an update. Retain old installations until affected sessions have closed and the rollback window has passed.
- If a policy disappears the managed build refuses to open personal features. Restore the last approved policy through the trusted administrator channel. Remove or disable conflicting per-user installations separately. See [production readiness and limits](deployment.md#before-production-use).
