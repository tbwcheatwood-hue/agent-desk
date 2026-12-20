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

## Uninstall

```bash
rm -f ~/.local/bin/agent-desk
rm -f ~/.local/share/applications/agent-desk.desktop
rm -f ~/Desktop/agent-desk.desktop
rm -rf ~/.local/share/agent-desk
```

This removes the launchers and Agent Desk data (conversations, memories, skills, schedules, generated Hermes profiles). It does not remove Hermes, Tim's Bridge, or your projects.

If you installed the Debian package, remove it with `sudo apt remove agent-desk` instead of deleting `/opt/agent-desk` by hand.
