"""Read subscription limits from the signed-in Codex and Claude Code CLIs."""

import concurrent.futures
import fcntl
import json
import os
import pty
import re
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import time
from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

HOME = Path.home()
TERMINAL_CONTROL = re.compile(
    rb"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]"
)
CLAUDE_WINDOWS = (
    ("5h", r"Current(?:session|5[- ]?hour(?:window)?)"),
    ("7d", r"Currentweek\(allmodels\)"),
)
STATUS_WINDOWS = {"5h": "five_hour", "7d": "seven_day"}
CACHE = Path(os.environ.get("NOMAD_CLAUDE_USAGE_CACHE", HOME / ".cache/nomad-plugin/claude.json"))
FRESH_SECONDS = 300


def read_claude_cache():
    try:
        cache = json.loads(CACHE.read_text())
        return {
            name: entry for name, entry in cache.items()
            if name in STATUS_WINDOWS and isinstance(entry, dict)
            and isinstance(entry.get("used"), (int, float))
            and isinstance(entry.get("observed"), (int, float))
            and (entry.get("reset") is None or isinstance(entry["reset"], (int, float)))
        } if isinstance(cache, dict) else {}
    except (OSError, ValueError):
        return {}


def save_claude_cache(windows, observed):
    if not windows:
        return
    CACHE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with CACHE.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        cache = read_claude_cache()
        for name, (used, reset) in windows.items():
            if observed >= cache.get(name, {}).get("observed", 0):
                cache[name] = {"used": used, "reset": reset, "observed": observed}
        with tempfile.NamedTemporaryFile(mode="w", dir=CACHE.parent, delete=False) as temp:
            try:
                json.dump(cache, temp)
                temp.flush()
                os.replace(temp.name, CACHE)
            finally:
                Path(temp.name).unlink(missing_ok=True)


def record_status_line(data):
    limits = data.get("rate_limits") or {}
    windows = {}
    for name, key in STATUS_WINDOWS.items():
        window = limits.get(key) or {}
        used = window.get("used_percentage")
        reset = window.get("resets_at")
        if isinstance(used, (int, float)) and 0 <= used <= 100:
            windows[name] = (used, reset if isinstance(reset, (int, float)) else None)
    save_claude_cache(windows, time.time())


def cli(name):
    executable = shutil.which(name)
    if executable:
        return executable
    for directory in (HOME / ".local/bin", HOME / ".npm-global/bin"):
        executable = shutil.which(name, path=str(directory))
        if executable:
            return executable
    if name == "codex":
        versions = (HOME / ".nvm/versions/node").glob("v*/bin/codex")
        candidates = [path for path in versions if os.access(path, os.X_OK)]
        if candidates:
            return str(max(candidates, key=lambda path: path.stat().st_mtime))
    raise FileNotFoundError(name)


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=0.4)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def window_name(minutes):
    if minutes % 1440 == 0:
        return f"{minutes // 1440}d"
    if minutes % 60 == 0:
        return f"{minutes // 60}h"
    return f"{minutes}m"


def codex_usage():
    executable = cli("codex")
    env = dict(os.environ)
    env["PATH"] = str(Path(executable).parent) + os.pathsep + env.get("PATH", "")
    with subprocess.Popen(
        [executable, "app-server", "--listen", "stdio://"], env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    ) as process:
        try:
            deadline = time.monotonic() + 6
            pending = b""

            def call(method, request_id=None, params=None):
                nonlocal pending
                request = {"method": method}
                if request_id is not None:
                    request["id"] = request_id
                if params is not None:
                    request["params"] = params
                process.stdin.write(json.dumps(request).encode() + b"\n")
                process.stdin.flush()
                if request_id is None:
                    return {}
                while time.monotonic() < deadline:
                    while b"\n" in pending:
                        line, pending = pending.split(b"\n", 1)
                        try:
                            response = json.loads(line)
                        except ValueError:
                            continue
                        if response.get("id") == request_id:
                            return response.get("result") or {}
                    if not select.select([process.stdout], [], [], max(0, deadline - time.monotonic()))[0]:
                        break
                    chunk = os.read(process.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    pending += chunk
                return {}

            init = call("initialize", 0, {"clientInfo": {"name": "nomad-widget", "version": "1"}})
            if not init:
                return []
            call("initialized")
            result = call("account/rateLimits/read", 1)
        finally:
            stop(process)

    limits = result.get("rateLimits") or {}
    windows = [window for window in (limits.get("primary"), limits.get("secondary")) if window]
    windows.sort(key=lambda window: window.get("windowDurationMins") or 0)
    return [
        [window_name(window["windowDurationMins"]), round(window["usedPercent"]), window.get("resetsAt")]
        for window in windows
        if window.get("windowDurationMins") and window.get("usedPercent") is not None
    ]


def claude_reset(text, zone):
    if not text:
        return None
    try:
        tz = ZoneInfo(zone) if zone else None
        now = datetime.now(tz)
        match = re.fullmatch(r"(?:(\w{3})(\d{1,2})at)?(\d{1,2})(?::(\d{2}))?(am|pm)", text, re.I)
        if not match:
            return None
        month, day, hour, minute, meridiem = match.groups()
        clock = now.replace(hour=int(hour) % 12 + 12 * (meridiem.lower() == "pm"),
                            minute=int(minute or 0), second=0, microsecond=0)
        if month:
            date = datetime.strptime(f"{month} {day} {now.year}", "%b %d %Y")
            clock = clock.replace(month=date.month, day=date.day)
            if clock < now:
                clock = clock.replace(year=now.year + 1)
        elif clock < now:
            clock += timedelta(days=1)
        return clock.timestamp()
    except (ValueError, ZoneInfoNotFoundError):
        return None


def claude_windows(raw):
    # Claude can place columns with cursor moves instead of literal spaces.
    screen = TERMINAL_CONTROL.sub(b"", raw).decode("utf-8", errors="replace")
    screen = re.sub(r"[^\S\r\n]+", "", screen)
    windows = []
    for name, heading in CLAUDE_WINDOWS:
        # Nonzero usage can leave Unicode block glyphs in front of the number.
        matches = re.findall(
            rf"{heading}[\r\n]+[\u2580-\u259f]*(\d+(?:\.\d+)?)%used"
            r"(?:[\r\n]+Resets([^\r\n(]+)(?:\(([^)]+)\))?)?",
            screen, re.I,
        )
        if matches:
            used, reset, zone = matches[-1]
            windows.append([name, round(float(used)), claude_reset(reset, zone)])
    return windows


def claude_usage_panel():
    # Start an isolated TTY using Claude's existing login. Only the built-in
    # /usage panel is opened. Never submit text through the model prompt.
    executable = cli("claude")
    cwd = Path(os.environ.get("NOMAD_CLAUDE_CWD", HOME / "code"))
    if not cwd.is_dir():
        cwd = HOME
    env = dict(os.environ, TERM="xterm-256color", LC_ALL="en_US.UTF-8")
    env.pop("CLAUDECODE", None)
    env.pop("CLAUDE_CODE_ENTRYPOINT", None)
    master, slave = pty.openpty()
    process = None
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 35, 104, 0, 0))
        process = subprocess.Popen(
            [executable, "--safe-mode", "--no-chrome"], cwd=cwd, env=env,
            stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
        )
        os.close(slave)
        slave = None

        def read(seconds, ready):
            deadline = time.monotonic() + seconds
            raw = b""
            while time.monotonic() < deadline:
                if not select.select([master], [], [], max(0, deadline - time.monotonic()))[0]:
                    break
                try:
                    raw += os.read(master, 65536)
                except OSError:
                    break
                if ready(raw):
                    break
            return raw

        prompt = "❯".encode()
        startup = read(2.5, lambda raw: prompt in raw)
        if prompt not in startup or b"trust" in startup.lower():
            return []
        os.write(master, b"/usage")

        def usage_menu(raw):
            text = TERMINAL_CONTROL.sub(b"", raw)
            text = re.sub(rb"\s+", b"", text).lower()
            return b"/usageshowsessioncost" in text

        if not usage_menu(read(1.5, usage_menu)):
            return []
        os.write(master, b"\r")
        screen = read(3.75, lambda raw: sum(reset is not None for _, _, reset in claude_windows(raw)) == len(CLAUDE_WINDOWS))
        return claude_windows(screen)
    finally:
        os.close(master)
        if slave is not None:
            os.close(slave)
        if process is not None:
            stop(process)


def claude_usage():
    now = time.time()
    cache = read_claude_cache()
    fresh = cache and all(
        now - entry["observed"] < FRESH_SECONDS
        and (entry.get("reset") is None or entry["reset"] > now)
        for entry in cache.values()
    )
    if not fresh:
        try:
            windows = claude_usage_panel()
            save_claude_cache({name: (used, reset) for name, used, reset in windows}, now)
        except (OSError, ValueError, TypeError, subprocess.SubprocessError):
            pass
        cache = read_claude_cache()
    windows = [[name, round(cache[name]["used"]), cache[name].get("reset")]
               for name in STATUS_WINDOWS if name in cache]
    oldest = min((entry["observed"] for entry in cache.values()), default=None)
    return windows, oldest


def reset_text(timestamp):
    if not timestamp:
        return "Reset time unavailable"
    date = datetime.fromtimestamp(timestamp)
    clock = date.strftime("%I:%M%p").lstrip("0").lower()
    if date.date() == datetime.now().date():
        return f"Resets {clock}"
    return f"Resets {date:%b} {date.day}, {clock}"


def usage():
    providers = (codex_usage, claude_usage)
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(providers)) as pool:
        requests = [pool.submit(provider) for provider in providers]
        result = []
        for request in requests:
            try:
                windows = request.result()
            except (OSError, ValueError, TypeError, subprocess.SubprocessError):
                windows = []
            result.append(windows)
    codex, claude = result
    windows, oldest = claude if claude else ([], None)
    providers = (codex, windows)
    return {
        "usage": [[[name, used] for name, used, reset in provider] for provider in providers],
        "resets": [[reset_text(reset) for name, used, reset in provider] for provider in providers],
        "claude_observed": oldest,
    }


if __name__ == "__main__":
    if "--claude-status-line" in sys.argv:
        record_status_line(json.load(sys.stdin))
    else:
        result = usage()
        print(json.dumps(result if "--snapshot" in sys.argv else result["usage"], separators=(",", ":")))
