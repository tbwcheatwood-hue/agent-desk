# Troubleshooting and uninstall

## Hermes is not reachable at 127.0.0.1:8650 or :8651

Open **Setup & live checks** and run live checks for that workspace, or press **Restart runtime**. Check the gateway log at `~/.local/share/agent-desk/homes/<workspace>/gateway.out`.

## A provider check fails

Run the provider locally (Borg gateway, LM Studio, or Ollama) or set the OpenAI key. Agent Desk does not fall back to another provider. For Borg, set `BORG_GATEWAY_KEY` or make sure the TOML file contains `[auth] gateway_api_key`. More detail: [providers.md](providers.md).

## The Bridge check fails

Confirm `~/.local/bin/tim-mcp-bridge` exists and works, approve one project folder, and make sure the project has at least one detected check in Build before enabling writes. Read the check detail in Setup.

## Build approvals keep appearing

That is intended: the Bridge runs with `trust: untrusted` in Build. Choose **Approve once**, **Allow for this session**, or **Always allow this tool**. Closing the approval dialog sends Deny.

## A run fails with "Hermes runtime is not ready"

Check the detail on the failure bubble and run Setup live checks. The runtime start can take a few seconds on first launch.

## The desktop shortcut does nothing

Run `./bin/agent-desk` from a terminal to see errors. On GNOME, right-click the desktop file and choose **Allow Launching** if it is not trusted. Make sure `~/.local/bin` is on `PATH`. Re-running `./install-linux.sh` refreshes the launcher, application menu entry, and desktop shortcut.

## A run or approval dialog seems stuck

Press **■ Stop run** in the composer. Agent Desk denies pending approvals and asks Hermes to cancel the run. If the app is closed while a run is active, it asks for confirmation before stopping the run.

If Agent Desk crashes or is killed during a run, reopen it with the same home. Startup recovery marks an unreachable or still-active run as `unknown`, denies pending local approvals, writes a recovery event to the timeline, and puts the last user message back in the composer so you can retry. Check **Run Timeline** for the recovery event before resending.

## I want a saved approval to stop applying

Open **Approvals & permissions** from the left rail. Session grants and always-allowed tools are listed with **Revoke** actions. Revoking removes the local grant immediately; the next matching Bridge call shows an approval dialog again. Approval history and export are in the same dialog.

## A conversation is missing or the list is too long

Use the conversation search box in the left rail. Archived conversations are hidden until **Archived** is checked. Right-click a conversation to rename, archive/unarchive, export to Markdown, or delete it. Deleting removes its messages, runs, events, artifacts, changes, approvals, and session permissions.

## Old data is taking space

Open **Setup & live checks** and use the old-activity cleanup action to remove events, artifacts, and changes older than the selected age. Conversations, messages, memory, skills, and schedules stay. To make a bug report, use **Export diagnostics** or **Copy environment summary** in Setup; secrets are redacted.

## The provider test or model refresh fails

Use the top-bar **Test** button for a real completion check, or **↻** to refresh models from `/models`. Read the status line for the exact error. For local providers, make sure the local server is running and the selected model is loaded; for OpenAI, check the workspace key under Setup → Keys and providers. There is no silent fallback to another provider.

## Checking for updates

Open Setup → About and click **Check for updates**. Agent Desk reads the latest GitHub Release and shows the result; it never downloads or installs an update automatically. Release notes for the current version are also available from the same tab and are shown after an update.

## Keyboard shortcuts

Press `F1` for the shortcut list. `Ctrl+N` starts a new conversation, `Ctrl+F` focuses conversation search, and `Ctrl+1`–`Ctrl+4` switch tabs. `Enter` sends and `Shift+Enter` adds a new line in the composer.

## Uninstall

```bash
rm -f ~/.local/bin/agent-desk
rm -f ~/.local/share/applications/agent-desk.desktop
rm -f ~/Desktop/agent-desk.desktop
rm -rf ~/.local/share/agent-desk
```

This removes the launchers and Agent Desk data (conversations, memories, skills, schedules, generated Hermes profiles). It does not remove Hermes, Tim's Bridge, or your projects.

If you installed the Debian package, remove it with `sudo apt remove agent-desk` instead of deleting `/opt/agent-desk` by hand.
