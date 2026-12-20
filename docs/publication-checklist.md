# Version 1.0.0 publication checklist

## Initial private push

- [x] Confirm the GitHub owner and repository name as `max-goodwin/UK-MacroPredict` and use private visibility.
- [x] Apply the approved [MIT licence](../LICENSE) to the original software. Keep the official datasets subject to the separate [data attribution and terms](../DATA_NOTICE.md).
- [x] Initialise local Git on `main` and use a repository-local author identity with the approved GitHub noreply address.
- [x] Review the approved paths for credentials, personal paths and unnecessary generated files. Verify the public data manifest and run all tests.
- [ ] Review the staged files and approve the first external push.
- [ ] Confirm the [Linux workflow](../.github/workflows/linux-tests.yml) passes on the exact intended release commit.
- [ ] Consider the prepared [release notes](../RELEASE_NOTES.md) and release tag after CI. Public visibility and hosting require separate approval.

## Staged paths

- Entry points and dependencies: `app.py`, `public_app.py`, `run_all.py`, `requirements.txt`.
- Source and tests: `src/`, `tests/`.
- Documentation and licensing: `README.md`, `LICENSE`, `DATA_NOTICE.md`, `AUDIT_REPORT.md`, `PROJECT_STATUS.md`, `RELEASE_NOTES.md`, `docs/`, and `reports/economic_observations.md`.
- Configuration: `.gitignore`, `.gitattributes`, `.github/workflows/linux-tests.yml`, `.streamlit/config.toml`.
- Public snapshot: all 31 files under `public_data/`. The manifest hashes exact bytes, so Git checks out the bundled CSV and JSON files with LF line endings.

The authoritative archive, backups, update snapshots, logs, local exports, virtual environments and credentials stay on the research machine.

## Commands after approval

Run from the project directory on a machine with working Git and GitHub CLI. If GitHub CLI needs authentication, use its browser flow. Review the staged filenames and change summary before committing.

```sh
git status --short --branch
git diff --cached --name-status
git diff --cached --check
git commit -m "Prepare UK MacroPredict v1.0.0"
gh auth status --hostname github.com
```

If the status check requires a login, run `gh auth login --hostname github.com --web --git-protocol https`. Confirm the active account is `max-goodwin`. Then create and push only the private repository. [GitHub CLI repository creation](https://cli.github.com/manual/gh_repo_create)

```sh
gh repo create max-goodwin/UK-MacroPredict --private --source=. --remote=origin --push
gh repo view max-goodwin/UK-MacroPredict --json visibility --jq .visibility
gh run list --repo max-goodwin/UK-MacroPredict --workflow linux-tests.yml --branch main
```

Verify that visibility is `PRIVATE` and that Linux CI passes for the intended commit before considering a release tag.
