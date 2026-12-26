# Setup and troubleshooting

Needs macOS 14 or later (window pictures use an API from macOS 14; tested on macOS 26) and Python 3.10 or later.

## Permissions, step by step

macOS gives permissions to the **app that runs provenance-cua**: Terminal, iTerm, your editor, or Claude. If you use it
from two apps, each needs its own.

1. In that app, run `provenance-cua status`. It should say `accessibility: MISSING` on a new Mac.
2. Open System Settings > Privacy & Security > **Accessibility**. Turn on the app you ran it from. If it isn't
   listed, add it with **+**.
3. Run `provenance-cua stop`, then `provenance-cua status`. It should now say `accessibility: ok`. Reading and acting
   work from here on.
4. Only for pictures and `find --ocr`: turn the same app on under **Screen & System Audio Recording**. Quit that app
   and open it again, because macOS applies this one at launch. Then run `provenance-cua stop` once more.
5. Try it: `provenance-cua open Calculator`.

## MCP clients

**Claude Code**

```sh
claude mcp add provenance-cua -- provenance-cua mcp              # this project
claude mcp add --scope user provenance-cua -- provenance-cua mcp # all your projects
```

The permission goes to the terminal you run `claude` in.

**Claude Desktop**: Settings > Developer > Edit Config opens
`~/Library/Application Support/Claude/claude_desktop_config.json`. Use the full path that `which provenance-cua`
prints, because apps started from the Dock don't see your shell's `PATH`:

```json
{
  "mcpServers": {
    "provenance-cua": { "command": "/full/path/to/provenance-cua", "args": ["mcp"] }
  }
}
```

Quit Claude Desktop and open it again. The permission goes to Claude.

**Without a permanent install**, uv can fetch it on each start: command `uvx`, arguments `provenance-cua mcp`.

## The skill, for agents with a shell

```sh
mkdir -p ~/.claude/skills/provenance-cua
provenance-cua skill > ~/.claude/skills/provenance-cua/SKILL.md
```

`provenance-cua skill --path` prints where the packaged file is. Run the copy again after an upgrade.

## Troubleshooting

| you see | do this |
|---|---|
| `command not found: provenance-cua` | `pipx ensurepath` or `uv tool update-shell`, then open a new terminal |
| `Accessibility permission is missing`, though it is on | Check that it is on for the app you run this from. Then `provenance-cua stop`. If that doesn't help, remove the app from the list and add it again. |
| `status` names Python or `launchd` under `permissions belong to` | It guessed wrong. Go by the app you run the command in. |
| `Screen Recording permission is missing` | Step 4 above, including quitting and reopening the app |
| `this Python lacks …` | The packages are missing from the Python it names. Reinstall with pipx or uv. From a checkout, `pip install -e .` in the Python you use. |
| `the provenance-cua daemon did not start` | Read the log file it names |
| `AF_UNIX path too long` | Set `PROVENANCE_CUA_HOME` to a shorter path |
| `open notes.txt` can't find the file | Use a full path. The daemon doesn't know your current folder. |
| Old behaviour after an upgrade | `provenance-cua stop`. The next command starts the new version. |
| A changed `PROVENANCE_CUA_…` setting has no effect | Same: the daemon reads its settings when it starts |
| `needs foreground` | Only real input can do that step. Repeat just that step with `--foreground`. |

To uninstall: `provenance-cua stop`, `pipx uninstall provenance-cua` (or `uv tool uninstall provenance-cua`), delete
`~/.provenance-cua`, and turn the permissions off again if nothing else needs them.
