import lvgl as lv
import wlsdk as wl

BG, RULE = 0x101618, 0x344349
TEXT, MUTED = 0xF4F8F2, 0xA1B5BA
GREEN, ORANGE, RED, BLUE = 0xC5F77C, 0xFFA45C, 0xFF998D, 0x8FC2FF
COLORS = (MUTED, GREEN, BLUE, ORANGE, RED, TEXT)
PROVIDER_COLORS = (0x6FE1BE, 0xF2A283)

snapshot = None
last_poll, last_reply, last_press = -4, 0, -1
limits, held, stale = False, False, False
rows = []
bars = []


def tint(obj, color):
    obj.set_style_bg_color(lv.color_hex(color), 0)
    obj.set_style_bg_opa(255, 0)


def box(x, y, w, h, color, parent=None):
    obj = lv.obj(parent or root)
    obj.remove_style_all()
    obj.remove_flag(lv.obj.FLAG.SCROLLABLE)
    obj.set_size(w, h)
    obj.set_pos(x, y)
    tint(obj, color)
    return obj


def label(y, height, width, font):
    obj = lv.label(root)
    obj.set_style_text_font(font, 0)
    obj.set_size(width, height)
    obj.set_pos(0, y)
    return obj


def put(obj, text, color):
    obj.set_text(text)
    obj.set_style_text_color(lv.color_hex(color), 0)


def start():
    global root, title, working, attention, dot, footer, width
    root = wl.ui.get_root()
    tint(root, BG)
    root.set_style_pad_all(0, 0)
    root.set_style_pad_left(12, 0)
    root.set_style_pad_right(12, 0)
    root.set_style_border_width(0, 0)
    root.remove_flag(lv.obj.FLAG.SCROLLABLE)
    wl.ui.set_disable_overlay(True)
    root.update_layout()

    w = root.get_content_width()
    width = w
    small, medium, big = wl.ui.FONT.SMALL, wl.ui.FONT.MEDIUM, wl.ui.FONT.BIG
    title = label(14, 47, w - 18, big)
    dot = box(w - 7, 26, 7, 7, MUTED)
    dot.set_style_radius(4, 0)
    box(0, 63, w, 1, RULE)
    working = label(75, 23, w, small)
    attention = label(100, 23, w, small)
    for i in range(3):
        y = 133 + i * 49
        rows.append((label(y, 28, w, medium), label(y + 26, 22, w, small)))
    footer = label(285, 23, w, small)
    draw()
    wl.rpc.register("rex.activity.snapshot", on_snapshot)
    wl.ui.set_grab_input(True)


def end():
    wl.ui.set_grab_input(False)


def draw_limits():
    if not bars:
        for i in range(4):
            y = (120, 153, 228, 277)[i]
            track = box(0, y, width, 5, RULE)
            bars.append((track, box(0, 0, 0, 5, PROVIDER_COLORS[i // 2], track)))
    data = snapshot.get("usage") if snapshot else None
    ready = data and isinstance(data[0], list)
    values = data if ready else ((), ())
    put(title, "Limits", TEXT)
    put(working, "Codex", PROVIDER_COLORS[0])
    put(rows[1][0], "Claude", PROVIDER_COLORS[1])
    put(rows[0][1], "", MUTED)
    put(rows[2][0], "", MUTED)
    put(footer, "Btn 1: Activity", MUTED)
    tint(dot, GREEN if values[0] and values[1] else ORANGE)
    labels = (attention, rows[0][0], rows[1][1], rows[2][1])
    for i in range(4):
        provider = values[i // 2]
        slot = i % 2
        track, fill = bars[i]
        if slot < len(provider):
            window, used = provider[slot]
            put(labels[i], window + "  " + str(used) + "% used", PROVIDER_COLORS[i // 2])
            fill.set_size(width if used >= 100 else (used * width + 50) // 100, 5)
            track.remove_flag(lv.obj.FLAG.HIDDEN)
        else:
            put(labels[i], "" if slot else ("Unavailable" if ready else "Loading..."), MUTED)
            track.add_flag(lv.obj.FLAG.HIDDEN)


def draw():
    if limits:
        draw_limits()
        return

    put(title, "Rex", TEXT)
    for track, fill in bars:
        track.add_flag(lv.obj.FLAG.HIDDEN)
    view = snapshot.get("view") if snapshot else None
    if stale:
        view = (3, (("No signal", 3),))
    elif not view:
        view = (0, (("Waiting for Input", 0),))

    tint(dot, COLORS[view[0]])
    labels = (working, attention, rows[0][0], rows[0][1], rows[1][0],
              rows[1][1], rows[2][0], rows[2][1], footer)
    text = view[1]
    for i in range(9):
        caption, ink = text[i] if i < len(text) else ("", 0)
        put(labels[i], caption, COLORS[ink])


def on_snapshot(ctx, data):
    global snapshot, last_reply, stale
    try:
        data["link"]
        last_reply = wl.time.get_elapsed()
        if data != snapshot or stale:
            snapshot = data
            stale = False
            draw()
    except Exception:
        wl.rpc.send_error(ctx, -32602, "Invalid Rex snapshot")
        return
    wl.rpc.send_response(ctx, True)


def on_event(kind, index, value):
    global limits, held, last_press
    if kind == wl.EVENT.BUTTON and index == 1:
        if value == wl.EVENT.BUTTON_UP:
            held = False
        elif value == wl.EVENT.BUTTON_DOWN and not held:
            held = True
            now = wl.time.get_elapsed()
            if now - last_press >= 0.6:
                last_press = now
                limits = not limits
                draw()


def update():
    global last_poll, stale
    now = wl.time.get_elapsed()
    if now - last_poll >= 4:
        last_poll = now
        wl.rpc.send_notify("rex.activity.request", {})
    if not stale and now - last_reply >= 12:
        stale = True
        if not limits:
            draw()
