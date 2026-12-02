import lvgl as lv
import wlsdk as wl

BG, RULE = 0x101618, 0x344349
TEXT, MUTED = 0xF4F8F2, 0xA1B5BA
GREEN, ORANGE, RED, BLUE = 0xC5F77C, 0xFFA45C, 0xFF998D, 0x8FC2FF

STATES = ("Idle", "Done", "Working", "Waiting", "Error")
COLORS = (MUTED, GREEN, BLUE, ORANGE, RED)
DETAILS = {"APPROVAL": "Approval", "QUESTION": "Question", "SIGN IN": "Sign in"}
LINKS = {
    "waiting": ("Connecting", MUTED, "Waiting for Input"),
    "stale": ("No signal", ORANGE, "Open Input"),
    "missing": ("Rex missing", ORANGE, "Install Rex"),
    "offline": ("Rex offline", ORANGE, "Open Rex"),
    "partial": ("Limited data", ORANGE, "No agents found"),
    "live": ("", GREEN, "No agent activity"),
}

link = "waiting"
last_poll, last_reply = -4, 0
last_snapshot = None
rows = []


def tint(obj, color):
    obj.set_style_bg_color(lv.color_hex(color), 0)
    obj.set_style_bg_opa(255, 0)


def box(x, y, width, height, color, radius=0):
    obj = lv.obj(root)
    obj.remove_style_all()
    obj.remove_flag(lv.obj.FLAG.SCROLLABLE)
    obj.set_size(width, height)
    obj.set_pos(x, y)
    obj.set_style_radius(radius, 0)
    tint(obj, color)
    return obj


def label(y, height, width, font, color, text=""):
    obj = lv.label(root)
    obj.set_style_text_font(font, 0)
    obj.set_style_text_color(lv.color_hex(color), 0)
    obj.set_size(width, height)
    obj.set_pos(0, y)
    obj.set_text(text)
    return obj


def put(obj, text, color):
    obj.set_text(text)
    obj.set_style_text_color(lv.color_hex(color), 0)


def count(value):
    return str(value) if value < 100 else "99+"


def start():
    global root, working, attention, heading_dot, message, extra
    root = wl.ui.get_root()
    tint(root, BG)
    root.set_style_pad_all(0, 0)
    root.set_style_pad_left(12, 0)
    root.set_style_pad_right(12, 0)
    root.set_style_border_width(0, 0)
    root.remove_flag(lv.obj.FLAG.SCROLLABLE)
    wl.ui.set_disable_overlay(True)

    root.update_layout()
    width = root.get_content_width()
    small, medium, big = wl.ui.FONT.SMALL, wl.ui.FONT.MEDIUM, wl.ui.FONT.BIG
    label(14, 47, width - 18, big, TEXT, "Rex")
    heading_dot = box(width - 7, 26, 7, 7, MUTED, 4)
    box(0, 63, width, 1, RULE)

    working = label(75, 23, width, small, BLUE)
    attention = label(100, 23, width, small, ORANGE)
    message = label(131, 23, width, small, MUTED)

    for index in range(3):
        y = 133 + index * 49
        name = label(y, 28, width, medium, TEXT)
        state = label(y + 26, 22, width, small, MUTED)
        rows.append((name, state))

    extra = label(285, 23, width, small, MUTED)
    wl.rpc.register("rex.activity.snapshot", on_snapshot)
    render("waiting")


def render(status, data=None):
    global link
    link = status
    caption, color, placeholder = LINKS[status]
    tint(heading_dot, color)
    reports = data["rows"] if data else ()
    if data:
        active, needs_you = data["active"], data["attention"]
        put(working, count(active) + " working", BLUE if active else MUTED)
        suffix = " needs you" if needs_you == 1 else " need you"
        put(attention, count(needs_you) + suffix, ORANGE if needs_you else MUTED)
        put(message, "" if reports else placeholder, MUTED)
    else:
        put(working, caption, color)
        put(attention, placeholder, MUTED)
        put(message, "", MUTED)

    index = 0
    for name, state in rows:
        if index < len(reports):
            agent, level, detail = reports[index]
            put(name, agent, TEXT)
            put(state, DETAILS.get(detail, STATES[level]), COLORS[level])
        else:
            put(name, "", TEXT)
            put(state, "", MUTED)
        index += 1

    remaining = data["total"] - len(reports) if data else 0
    if remaining > 0:
        put(extra, "+" + count(remaining) + " more", MUTED)
    else:
        put(extra, caption if data else "", color)


def on_snapshot(ctx, data):
    global last_reply, last_snapshot
    try:
        status = data["link"]
        if link != status or data != last_snapshot:
            render(status, data if status in ("live", "partial") else None)
            last_snapshot = data
        last_reply = wl.time.get_elapsed()
    except Exception:
        wl.rpc.send_error(ctx, -32602, "Invalid Rex snapshot")
        return
    wl.rpc.send_response(ctx, True)


def update():
    global last_poll
    now = wl.time.get_elapsed()
    if now - last_poll >= 4:
        last_poll = now
        wl.rpc.send_notify("rex.activity.request", {})
    if link != "stale" and now - last_reply >= 12:
        render("stale")
