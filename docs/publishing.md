# Publishing checklist

For the person who releases. Nothing here is automated, and CI never uploads.

**The name.** On 2026-12-25 `provenance-cua` was free on PyPI: `https://pypi.org/pypi/provenance-cua/json` and
`https://pypi.org/simple/provenance-cua/` both returned 404. A 404 is not a reservation, and PyPI can still refuse a
name. Look again on the day:

```sh
curl -s -o /dev/null -w '%{http_code}\n' https://pypi.org/pypi/provenance-cua/json    # 404 = no such project
```

## Before the first push to a public repo

1. `python3 scripts/check_clean.py --history --words "$(whoami),$(hostname -s)"` says `clean`. Add your real name and
   other names you don't want public to `--words`.
2. Read the identities it lists. Author names, emails, dates and time zones of every commit become public, and a new
   commit can't change them. If they aren't what you want, start the public repo from one fresh commit instead.
3. Push only the branch you mean to publish. Other local branches may hold unfinished work.
4. On GitHub, turn on Settings > Security > **Private vulnerability reporting**. `SECURITY.md` relies on it.
5. Add the repository to `pyproject.toml`:

   ```toml
   [project.urls]
   Repository = "https://github.com/OWNER/provenance-cua"
   Issues = "https://github.com/OWNER/provenance-cua/issues"
   ```

6. In `README.md`, turn relative links (`docs/…`, `skills/…`, `SECURITY.md`) into full GitHub links. They don't work on
   the PyPI page otherwise.
7. Wait for CI to pass.

## Every release

1. Set `__version__` in `src/provenance_cua/__init__.py`. It is the only copy of the version.
2. Date the entry in `CHANGELOG.md`.
3. Run the tests on a Mac with Accessibility granted, so the live tests don't skip: `python3 -m pytest -q`. When
   nobody needs the Mac for a minute, also `PROVENANCE_CUA_E2E=1 python3 -m pytest -q tests/test_e2e.py`.
4. Commit, then build from a clean checkout:

   ```sh
   git status --short                 # prints nothing
   rm -rf dist build
   python3 -m build
   python3 -m twine check --strict dist/*
   tar tzf dist/*.tar.gz; unzip -l dist/*.whl      # only files you expect, nothing from bench/
   ```

5. Try the wheel in a fresh environment:

   ```sh
   python3 -m venv /tmp/pcua-try && /tmp/pcua-try/bin/pip install dist/*.whl
   cd /tmp && export PROVENANCE_CUA_HOME=/tmp/pcua-try-home
   pcua-try/bin/provenance-cua --version
   pcua-try/bin/provenance-cua skill | head -3
   pcua-try/bin/provenance-cua status && pcua-try/bin/provenance-cua stop
   ```

6. Upload to TestPyPI first (it needs its own account), and look at the page:
   `python3 -m twine upload --repository testpypi dist/*`
7. Upload for real: `python3 -m twine upload dist/*`. This can't be undone. A version number can be used only once,
   even after you delete the release.
8. Tag it: `git tag vX.Y.Z && git push origin vX.Y.Z`.
9. Check `pipx install provenance-cua` from a new terminal.

For the first upload you need a PyPI account with two-factor login and an account-wide API token. Afterwards replace it
with a token for this project only. Paste the token when twine asks. Never put it in a file in the repo.
