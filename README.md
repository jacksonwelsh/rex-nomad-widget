# Rex Activity for Nomad [E] v1

A 170×320 widget for the Nomad [E] v1. It shows how many agents are working or need attention, then lists the three highest-priority agent statuses. Orange marks agents waiting for approval, an answer, or sign-in. Red marks errors, blue marks active work, and green marks completed work.

[Preview with sample activity](preview.png)

## Load the widget

Work Louder published the [Nomad v1 SDK firmware and matching Input build](https://github.com/worklouder/input-releases-internal/releases/tag/sdk-alpha-0.1) together. The Apple Silicon Input build is `input-0.15.0-sdk.1-arm64.dmg`. The firmware asset is `firmware_v0.9.0-sdk.1_merged.bin`. Back up your keyboard configuration before changing firmware.

1. Connect the Nomad [E] v1 over USB and open the SDK build of Input with the experimental firmware installed.
2. In Input, open **Widgets → Custom Widget → Settings**. Upload [app.py](app.py) and [worker.py](worker.py) from their respective tabs.
3. Open Rex on the same Mac. Hold **Fp** and turn the **left dial** to reach the custom widget. The dot beside the Rex heading turns green when connected.

The [Work Louder SDK docs](https://worklouder.notion.site/sdk-docs) describe the editor and both scripts. The installed public Input 1.1.0 build showed only built-in widgets on firmware 0.9.0.

## What Rex reports

Input queries the local Rex CLI every four seconds while the widget is visible. It reads [Rex program-status records](https://www.superlogical.com/rex/docs/build/program-status) from placed terminal panes across local sessions. An agent appears once per pane when it reports a recognized app name. If one of its child tasks is waiting or has errored, that status takes priority. The keyboard receives agent names and states. Only those fields and summary counts cross the widget RPC connection.

**Rex offline** means Input could not query Rex. **No signal** means the widget has gone 12 seconds without a reply from the Input worker. **Limited data** means Rex was reachable but some sessions or panes could not be queried.
