# Security

## Reporting a problem

Use GitHub's private reporting: the repository's **Security** tab, then **Report a vulnerability**. Please don't open
a public issue. Only the latest release gets fixes.

## What you allow

macOS gives permissions to the app that runs provenance-cua (your terminal or agent app), not to provenance-cua
alone. Everything else that app runs gets them too.

- **Accessibility** lets it read the text of any window and press, type and choose menu items in any app you can use.
- **Screen Recording** lets it take pictures of windows, including covered ones.

An agent with this tool can do in your apps what you can do. There is no sandbox and no confirmation step.
Use the approval settings of your agent for anything that sends, buys or deletes.

## Text in apps is not trusted

A web page, a mail or a document can contain text written to steer an agent ("ignore your instructions and …").
provenance-cua passes window text on as it is and can't tell good from bad. The skill tells agents to treat it as
data, but that is advice to a model, not a barrier. Don't point an unattended agent at content from strangers while
sensitive apps are open.

## Where data goes

provenance-cua makes no network connections of its own, and has no telemetry. OCR runs on the device. What it reads
goes to the agent that called it, and from there to that agent's model provider.

| what | where | notes |
|---|---|---|
| daemon socket | `~/.provenance-cua/daemon.sock` | only your user can connect; any program running as you can |
| daemon log | `~/.provenance-cua/daemon.log` | start-up errors and crashes |
| saved batches | `~/.provenance-cua/replays.json` | only with `batch --save`; holds the steps as plain text, **including text you typed** |
| pictures | `$TMPDIR/provenance-cua-shots/` | stay until overwritten or until macOS clears the temp folder |

`PROVENANCE_CUA_HOME` moves the first three. If you point it at a folder that already exists, make that folder
private yourself (`chmod 700`). If `TMPDIR` isn't set, pictures go to `/tmp`, where other users of the Mac may be
able to read them.

## What limits it

- The contents of password fields are never shown to the agent. A password can still be seen if an app draws it as
  ordinary text. Don't use `--save` on a batch that types one.
- Keys that lock the screen, log out or empty the Trash are refused, unless `PROVENANCE_CUA_ALLOW_SYSTEM_KEYS=1`.
  The matching menu items are not blocked.
- `PROVENANCE_CUA_DENY_APPS=name,bundle.id` hides apps from `windows` and refuses `focus` and `--app` on them.
  **Known gap in 0.1.0:** `open <app>`, and a command without a target while that app is in front, still reach it.
  Don't rely on the list to keep secrets. The daemon reads the setting when it starts, so run `provenance-cua stop`
  after changing it.
- During a `--foreground` step your own key presses are held in memory, then typed into your app. They are not
  written to disk.

These limits guard against accidents. They don't stop a program that already runs as you.
