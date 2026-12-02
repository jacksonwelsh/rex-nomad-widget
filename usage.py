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
import termios
import time
from pathlib import Path

HOME = Path.home()
TERMINAL_CONTROL = re.compile(
    rb"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]"
)
CLAUDE_WINDOWS = (
    ("5h", r"Current(?:session|5[- ]?hour(?:window)?)"),
    ("7d", r"Currentweek\(allmodels\)"),
)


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
        [window_name(window["windowDurationMins"]), round(window["usedPercent"])]
        for window in windows
        if window.get("windowDurationMins") and window.get("usedPercent") is not None
    ]


def claude_windows(raw):
    # Claude can place columns with cursor moves instead of literal spaces.
    screen = TERMINAL_CONTROL.sub(b"", raw).decode("utf-8", errors="replace")
    screen = re.sub(r"[^\S\r\n]+", "", screen)
    windows = []
    for name, heading in CLAUDE_WINDOWS:
        matches = re.findall(rf"{heading}[\r\n]+(\d+(?:\.\d+)?)%used", screen, re.I)
        if matches:
            windows.append([name, round(float(matches[-1]))])
    return windows


def claude_usage():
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
        screen = read(3.75, lambda raw: len(claude_windows(raw)) == len(CLAUDE_WINDOWS))
        return claude_windows(screen)
    finally:
        os.close(master)
        if slave is not None:
            os.close(slave)
        if process is not None:
            stop(process)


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
        return result


if __name__ == "__main__":
    print(json.dumps(usage(), separators=(",", ":")))
