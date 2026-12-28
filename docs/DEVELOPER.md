# Developer reproduction and backups

Release candidate: 1.0.0. Supported runtime Python 3.11–3.12, no third-party runtime dependencies. Linux build/install verified locally; CI matrix targets 3.11 and 3.12. Other operating systems and Python versions are not certified by this local test.

## Build and verify

From a clean source checkout, use Python 3.11 or 3.12:

```bash
python -m venv .venv
# Activate the venv using your operating system's instructions.
python -m pip install setuptools wheel build
python -B -m unittest discover -s tests -v
python -m build --no-isolation
```

The build frontend, setuptools and wheel are **developer-only** dependencies. Record their actual versions and archive SHA-256 digests for release traceability. Copy the generated wheel and source archive to private release staging; do not commit them. The build result is reproducible in behavior; byte-for-byte artifact reproducibility across different tool versions and filesystems is not claimed.

Create and activate a second fresh virtual environment outside the checkout and run:

```bash
python -m pip install --no-index --no-deps /path/to/finance_kpi_dashboard-1.0.0-py3-none-any.whl
python /path/to/source/scripts/smoke_install.py
```

The smoke script executes installed entry points from an unrelated temporary working directory, creates fictional inputs, and verifies the end-to-end workflow. To rebuild without the optional build frontend, from a clean source copy and an environment with setuptools/wheel, call `setuptools.build_meta.build_sdist(...)` and `build_wheel(...)` with absolute output paths; rebuild the wheel from the unpacked source archive to check resource inclusion.

## Backup and restore checklist

- Archive a clean, reviewed source checkout including hidden repository configuration, tests, docs, web assets and public example configuration where applicable. Keep version/commit, build tool versions, test results and checksums with release artifacts. Do not archive a working directory indiscriminately.
- Keep source history and release archives independently backed up in private owner-controlled storage. Verify archive integrity and unpack into a fresh directory, rather than overwriting a working copy.
- Generated financial records, local configs, private data, credentials, exports, databases and reviewer decisions **must not** be included in source or shared archive. Where a customer needs those operational backups, use a separate encrypted, access-controlled system per its policy. Credentials stay in an approved secret manager.
- Restore application code by checking the reviewed version/hash, rebuilding or installing the local wheel, then running the smoke workflow. Reconnect private data only after validating schema, provenance and authorization. Do not copy secrets into examples.
- For real accounting data, follow the documented vendor, review and reconciliation gates. Re-running synthetic tests does not certify vendor compatibility or accounting judgment.

No redistribution rights or license are granted here. Public release and licensing require owner review.
