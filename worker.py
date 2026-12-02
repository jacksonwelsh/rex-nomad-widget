"""Work Louder Input worker for Rex Activity."""

import asyncio
import json

REQUEST = "rex.activity.request"
SNAPSHOT = "rex.activity.snapshot"
USAGE_REFRESH_SECONDS = 300
USAGE_COMMAND = r"""
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
exec python3 "${NOMAD_USAGE_HELPER:-$HOME/code/nomad-plugin/usage.py}"
"""
usage_cache = None

# Input starts from the GUI and may not inherit the interactive shell's PATH.
# Keep this command fixed. Device input and Rex records never enter the shell.
REX_COMMAND = r"""
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
rex_bin=$(command -v rex)
if [ -z "$rex_bin" ]; then
    rex_bin="$HOME/Library/Application Support/com.superlogical.rex/RexServer/Versions/Current/Rex Server.app/Contents/MacOS/rex"
fi
if [ ! -x "$rex_bin" ]; then
    printf '%s\n' '{"link":"missing"}'
    exit 0
fi
exec "$rex_bin" --autostart=false --timeout 1s do --json -e '
local listing = rex.call("session.list")
if not listing then
    return {link = "offline"}
end
local terminal = "com.superlogical.terminal"
local result = {link = "live", reports = {}}
for _, session in ipairs(listing.sessions or {}) do
    local attached = rex.session.attach{session_id = session.session_id}
    local view = attached and rex.session.list_blocks{session_id = session.session_id}
    if not view then
        result.link = "partial"
    end
    for _, block in ipairs(view and view.blocks or {}) do
        if block.creator_name == terminal and block.placement == "placed" then
            local status = rex.call(terminal .. ".program_status", {
                session_id = session.session_id, block_id = block.block_id, args = {}
            })
            if not status then
                result.link = "partial"
            end
            for _, record in ipairs(status and status.records or {}) do
                table.insert(result.reports, {
                    pane = block.block_id, app = record.effective_app or record.app,
                    state = record.state, kind = record.kind, updated = record.updated_at
                })
            end
        end
    end
end
return result'
"""

AGENTS = {
    "codex": "Codex",
    "openai-codex": "Codex",
    "claude": "Claude",
    "claude-code": "Claude",
    "gemini": "Gemini",
    "gemini-cli": "Gemini",
    "copilot": "Copilot",
    "github-copilot": "Copilot",
    "opencode": "OpenCode",
    "cursor": "Cursor",
    "cursor-agent": "Cursor",
    "amp": "Amp",
    "aider": "Aider",
    "pi": "Pi",
}

# More urgent reports win within a pane, including a blocked child task.
PRIORITY = {"error": 4, "blocked": 3, "working": 2, "done": 1, "idle": 0}
WAITING = {"permission": "APPROVAL", "question": "QUESTION", "auth": "SIGN IN"}
STATES = ("Idle", "Done", "Working", "Waiting", "Error")


def activity_view(snapshot):
    link = snapshot["link"]
    if link == "missing":
        return [3, [["Install Rex", 3]]]
    if link == "offline":
        return [3, [["Rex offline", 3], ["Open Rex", 0]]]

    active, attention = snapshot["active"], snapshot["attention"]
    suffix = " needs you" if attention == 1 else " need you"
    labels = [
        [f"{active} working", 2 if active else 0],
        [f"{attention}{suffix}", 3 if attention else 0],
    ]
    for name, state, detail in snapshot["rows"]:
        labels.extend(([name, 5], [detail.capitalize() if detail else STATES[state], state]))
    labels.extend([["", 0]] * (8 - len(labels)))
    remaining = snapshot["total"] - len(snapshot["rows"])
    footer = "Limited data" if link == "partial" else "Btn 1: Limits"
    labels.append([f"+{remaining} more" if remaining else footer, 0])
    return [3 if link == "partial" else 1, labels]


def summarize(raw):
    try:
        result = json.loads(raw)
        link = result["link"]
    except (ValueError, TypeError, KeyError):
        return {"link": "offline"}

    if link in ("missing", "offline"):
        return {"link": link}
    if link not in ("live", "partial"):
        return {"link": "offline"}

    by_pane = {}
    for report in result.get("reports") or []:
        agent = AGENTS.get((report.get("app") or "").lower())
        pane = report.get("pane")
        if not agent or not pane:
            continue
        state = report.get("state")
        priority = PRIORITY.get(state, 0)
        updated = report.get("updated") or ""
        key = (pane, agent)
        candidate = (priority, updated, agent, report.get("kind"))
        if key not in by_pane or candidate[:2] > by_pane[key][:2]:
            by_pane[key] = candidate

    agents = sorted(by_pane.values(), key=lambda item: item[:3], reverse=True)
    rows = [
        [agent, priority, WAITING.get(kind, "WAITING") if priority == 3 else ""]
        for priority, _, agent, kind in agents[:3]
    ]
    return {
        "link": link,
        "active": sum(priority == 2 for priority, *_ in agents),
        "attention": sum(priority >= 3 for priority, *_ in agents),
        "total": len(agents),
        "rows": rows,
    }


def handle_notify(method, params):
    if method != REQUEST:
        return
    try:
        snapshot = summarize(exec_process(REX_COMMAND))
        send_rpc(SNAPSHOT, {"link": snapshot["link"], "view": activity_view(snapshot), "usage": usage_cache})
    except Exception:
        log("Rex Activity: snapshot request failed")


async def read_usage():
    from js import Object, process
    from pyodide.ffi import to_js

    # Input's exec_process is synchronous, even inside an async function.
    children = process.getBuiltinModule("node:child_process")
    util = process.getBuiltinModule("node:util")
    run = util.promisify(children.exec)
    options = to_js({"timeout": 10000, "maxBuffer": 65536}, dict_converter=Object.fromEntries)
    result = await run(USAGE_COMMAND, options)
    return json.loads(result.stdout)


async def refresh_usage():
    global usage_cache
    while True:
        try:
            usage_cache = await read_usage()
            log(f"Rex limits refreshed ({sum(bool(line) for line in usage_cache)}/2 providers)")
        except Exception:
            usage_cache = [[], []]
            log("Rex limits refresh failed")

        await asyncio.sleep(USAGE_REFRESH_SECONDS)


if "register_notify" in globals():
    register_notify(REQUEST)
    usage_refresh_task = asyncio.ensure_future(refresh_usage())
