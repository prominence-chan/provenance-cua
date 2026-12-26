# Contributing

You need a Mac with macOS 14 or later and Python 3.10 or later.

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
python3 -m pytest -q
```

- The unit tests touch no app. `tests/test_live.py` starts its own small app far off screen, and skips itself without
  the Accessibility permission. `tests/test_e2e.py` drives the real Calculator and Finder, and only runs with
  `PROVENANCE_CUA_E2E=1`.
- A behaviour change comes with a test that fails without it.
- Background is the promise: a step must not move the cursor, bring an app forward or take the keyboard unless it
  says `--foreground`.
- Replies cost tokens. Keep them, the MCP schema and the skill file short.
- Edit the skill in `src/provenance_cua/SKILL.md`, then copy it to `skills/provenance-cua/SKILL.md`. A test checks
  that the two are the same.
- No personal data in commits: no home paths, emails, tokens, or text and pictures from your own apps.
  `python3 scripts/check_clean.py` checks the tracked files, and the tests run it.
- To work beside an installed copy, set `PROVENANCE_CUA_HOME` to a short path such as `/tmp/pcua-dev`, so each has
  its own daemon. Unix socket paths can't be long.

Report security problems as described in [SECURITY.md](SECURITY.md), not in a public issue.
