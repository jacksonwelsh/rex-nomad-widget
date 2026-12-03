# Rex Activity for Nomad [E] v1

A 170×320 widget for the Nomad [E] v1. It shows how many agents are working or need attention, then lists the three highest-priority agent statuses. Orange marks agents waiting for approval, an answer, or sign-in. Red marks errors, blue marks active work, and green marks completed work.

[Preview with sample activity](preview.png)

## Load the widget

Work Louder published the [Nomad v1 SDK firmware and matching Input build](https://github.com/worklouder/input-releases-internal/releases/tag/sdk-alpha-0.1) together. The Apple Silicon Input build is `input-0.15.0-sdk.1-arm64.dmg`. The firmware asset is `firmware_v0.9.0-sdk.1_merged.bin`. Back up your keyboard configuration before changing firmware.

1. Connect the Nomad [E] v1 over USB and open the SDK build of Input with the experimental firmware installed.
2. In Input, open **Widgets → Custom Widget → Settings**. Upload [app.py](app.py) and [worker.py](worker.py) from their respective tabs.
3. Open Rex on the same Mac. Hold **Fp** and turn the **left dial** to reach the custom widget. The dot beside the Rex heading turns green when connected.

The [Work Louder SDK docs](https://worklouder.notion.site/sdk-docs) describe the editor and both scripts. The installed public Input 1.1.0 build showed only built-in widgets on firmware 0.9.0.

## Usage limits

Press **button 1** to switch between Rex Activity and Limits. Each reported usage window has its own progress bar, percentage used, and reset time in the Mac's local time. Input fetches the values in the background when the worker starts and every five minutes afterward. The keyboard keeps the latest values from the regular activity updates, so switching pages does not trigger a new request.

The worker runs [usage.py](usage.py) on the Mac with Python 3. It expects the checkout at `~/code/nomad-plugin` by default. For another location, set `NOMAD_USAGE_HELPER` in Input's environment or update `USAGE_COMMAND` before uploading `worker.py`. Keep both CLIs signed in on that Mac. The Limits page shows a small age beside a provider's name when its oldest displayed reading is more than ten minutes old.

- Codex uses the [app-server rate limits method](https://learn.chatgpt.com/docs/app-server#6-rate-limits-chatgpt), which may return fewer windows depending on the plan.
- Claude Code's [status-line JSON](https://code.claude.com/docs/en/statusline#rate-limit-usage) is the primary source. Configure a command status line to run `python3 /absolute/path/to/usage.py --claude-status-line`. The collector reads only the 5-hour and 7-day limit fields and their reset times, then caches the readings locally. When the data is stale or a window resets, the helper tries the signed-in `/usage` panel from `~/code` or the trusted directory set by `NOMAD_CLAUDE_CWD`. A failed lookup keeps the last good values and their age. **Unavailable** means there is no cached Claude reading.

## What Rex reports

Turn the left dial on Rex Activity to scroll through the agents. The totals stay at the top, and the footer shows the visible range when there are more than three agents. Turns redraw cached rows locally. Longer lists load the next window with the regular background poll. If Input stops replying, the widget keeps the last good activity on screen and retries after the outstanding request has had time to expire.

Input queries the local Rex CLI every four seconds while the widget is visible. It reads [Rex program-status records](https://www.superlogical.com/rex/docs/build/program-status) from placed terminal panes across local sessions. An agent appears once per pane when it reports a recognized app name. If one of its child tasks is waiting or has errored, that status takes priority. When Codex reports that it is still working, the worker also checks its terminal for the visible pending-question controls. The keyboard receives the status and summary counts, while the terminal text stays in Rex.

**Rex offline** means Input could not query Rex. **No signal** means the widget has gone 12 seconds without a reply from the Input worker. **Limited data** means Rex was reachable but some sessions or panes could not be queried.
