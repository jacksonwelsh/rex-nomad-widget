"""Work Louder Input worker for Rex Activity."""

import asyncio
import json
import time

REQUEST = "rex.activity.request"
SNAPSHOT = "rex.activity.snapshot"
USAGE_REFRESH_SECONDS = 300
USAGE_STALE_SECONDS = 600
MIN_SNAPSHOT_INTERVAL = 3.5
USAGE_COMMAND = r"""
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
exec python3 "${NOMAD_USAGE_HELPER:-$HOME/code/nomad-plugin/usage.py}" --snapshot
"""
usage_cache = None
activity_task = None
last_snapshot_sent = float("-inf")


def usage_age(observed, now):
    if observed is None or now - observed <= USAGE_STALE_SECONDS:
        return ""
    minutes = int((now - observed) // 60)
    if minutes < 60:
        return f"{minutes}m ago"
    if minutes < 1440:
        return f"{minutes // 60}h ago"
    return f"{minutes // 1440}d ago"


def cache_usage(current, previous):
    if current["usage"][0]:
        current["codex_observed"] = time.time()
    elif previous and previous["usage"][0]:
        current["usage"][0] = previous["usage"][0]
        current["resets"][0] = previous["resets"][0]
        current["codex_observed"] = previous["codex_observed"]
    return current


def limit_labels(cache):
    if cache is None:
        return None
    rows = []
    for provider, resets in zip(cache["usage"], cache.get("resets", ((), ()))):
        for index in range(2):
            if index < len(provider):
                name, used = provider[index]
                reset = resets[index] if index < len(resets) else "Reset time unavailable"
                rows.append([f"{name}  {used}% used", used, reset])
            else:
                rows.append(None)
    return rows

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

-- Async Codex questions can leave its OSC 7501 status at working. Look for
-- the TUI controls near the bottom of that pane. Keep text inside Rex.
local function has_codex_question(session_id, block_id)
    local function call(method, args)
        return rex.call(terminal .. "." .. method, {
            session_id = session_id, block_id = block_id, args = args
        })
    end
    local capture = call("format", {format = "text", trim = true, max_bytes = 8192})
    if not capture then return false end
    if capture.id and capture.total then
        capture = call("blob_read", {
            id = capture.id, offset = math.max(0, capture.total - 8192), max_bytes = 32768
        })
        if not capture then return false end
    end
    local lines = {}
    for line in ((capture.data or capture.content or "") .. "\n"):gmatch("([^\n]*)\n") do
        lines[#lines + 1] = line
    end
    for index = math.max(1, #lines - 20), #lines do
        local line = lines[index]
        local badge = line:match("^  %? [1-9]%d* questions?%s*$")
            or line:match("^  %? [1-9]%d* questions? · ")
        local editor = line:match("^%s+enter submit%s+")
            and line:find(" skip", 1, true) and line:find("main prompt", 1, true)
        if badge or editor then
            local size = call("size", {})
            return size ~= nil and #lines - index < size.rows
        end
    end
    return false
end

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
            local codex_question
            for _, record in ipairs(status and status.records or {}) do
                local app = record.effective_app or record.app
                if (app == "codex" or app == "openai-codex") and record.state == "working" then
                    if codex_question == nil then
                        local ok, pending = pcall(has_codex_question, session.session_id, block.block_id)
                        codex_question = ok and pending
                    end
                end
                table.insert(result.reports, {
                    pane = block.block_id, app = app, state = record.state,
                    kind = record.kind, updated = record.updated_at,
                    pending_question = record.state == "working"
                        and (app == "codex" or app == "openai-codex") and codex_question or nil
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


def activity_view(snapshot, offset=0):
    link = snapshot["link"]
    if link == "missing":
        return [["Install Rex", 3], ["", 0], []]
    if link == "offline":
        return [["Rex offline", 3], ["Open Rex", 0], []]

    active, attention = snapshot["active"], snapshot["attention"]
    suffix = " needs you" if attention == 1 else " need you"
    return [
        [f"{active} working", 2 if active else 0],
        [f"{attention}{suffix}", 3 if attention else 0],
        [
            [name, detail.capitalize() if detail else STATES[state], state]
            for name, state, detail in snapshot["rows"][offset:offset + 6]
        ],
    ]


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
        inferred = state == "working" and agent == "Codex" and report.get("pending_question") is True
        kind = report.get("kind")
        if inferred:
            priority = PRIORITY["blocked"]
            kind = "question"
        candidate = (priority, not inferred, updated, agent, kind)
        if key not in by_pane or candidate[:3] > by_pane[key][:3]:
            by_pane[key] = candidate

    agents = sorted(by_pane.values(), key=lambda item: (item[0], item[2], item[3]), reverse=True)
    rows = [
        [agent, priority, WAITING.get(kind, "WAITING") if priority == 3 else ""]
        for priority, _, _, agent, kind in agents
    ]
    return {
        "link": link,
        "active": sum(priority == 2 for priority, *_ in agents),
        "attention": sum(priority >= 3 for priority, *_ in agents),
        "total": len(agents),
        "rows": rows,
    }


def handle_notify(method, params):
    global activity_task
    if method != REQUEST:
        return
    if activity_task is not None and not activity_task.done():
        return
    if time.monotonic() - last_snapshot_sent < MIN_SNAPSHOT_INTERVAL:
        return
    activity_task = asyncio.ensure_future(send_activity(params))


async def send_activity(params):
    global last_snapshot_sent
    try:
        if hasattr(params, "to_py"):
            params = params.to_py()
        offset = params.get("offset", 0) if isinstance(params, dict) else 0
        try:
            snapshot = summarize(await run_host(REX_COMMAND, 5000))
        except Exception:
            snapshot = {"link": "offline"}
        total = snapshot.get("total", 0)
        start = max(0, min(offset - 1, total - 6)) if isinstance(offset, int) else 0
        cache = usage_cache or {}
        now = time.time()
        send_rpc(SNAPSHOT, {
            "link": snapshot["link"], "activity": activity_view(snapshot, start),
            "limits": limit_labels(usage_cache),
            "usage_age": [usage_age(cache.get(key), now) for key in ("codex_observed", "claude_observed")],
            "scroll": [start, total],
        })
        last_snapshot_sent = time.monotonic()
    except Exception:
        log("Rex Activity: snapshot request failed")


async def run_host(command, timeout):
    from js import Object, process
    from pyodide.ffi import to_js

    # Input's exec_process is synchronous, even inside an async function.
    children = process.getBuiltinModule("node:child_process")
    util = process.getBuiltinModule("node:util")
    run = util.promisify(children.exec)
    options = to_js({"timeout": timeout, "maxBuffer": 65536}, dict_converter=Object.fromEntries)
    result = await run(command, options)
    return result.stdout


async def refresh_usage():
    global usage_cache
    while True:
        try:
            current = json.loads(await run_host(USAGE_COMMAND, 10000))
            count = sum(bool(rows) for rows in current["usage"])
            usage_cache = cache_usage(current, usage_cache)
            log(f"Rex limits refreshed ({count}/2 providers)")
        except Exception:
            if usage_cache is None:
                usage_cache = {"usage": [[], []]}
            log("Rex limits refresh failed")

        await asyncio.sleep(USAGE_REFRESH_SECONDS)


if "register_notify" in globals():
    register_notify(REQUEST)
    usage_refresh_task = asyncio.ensure_future(refresh_usage())
