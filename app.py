import gc
import lvgl as lv
import wlsdk as wl

gc.collect()

BG, RULE = 0x101618, 0x344349
MUTED, GREEN, BLUE, ORANGE, RED, TEXT = (
    0xA1B5BA, 0xC5F77C, 0x8FC2FF, 0xFFA45C, 0xFF998D, 0xF4F8F2,
)
COLORS = (MUTED, GREEN, BLUE, ORANGE, RED)
PROVIDERS = (0x6FE1BE, 0xF2A283)

snapshot = {
    "activity": (("Waiting for Input", 0), ("", 0), ()),
    "scroll": (0, 0),
}
next_poll = last_reply = offset = 0
limits = held = stale = False
labels, bars = [], []


def bar(parent, y, w, color):
    obj = lv.obj(parent)
    obj.remove_style_all()
    obj.remove_flag(lv.obj.FLAG.SCROLLABLE)
    obj.set_size(w, 4)
    obj.set_pos(0, y)
    obj.set_style_bg_color(lv.color_hex(color), 0)
    obj.set_style_bg_opa(255, 0)
    return obj


def label(y, font):
    obj = lv.label(root)
    obj.set_style_text_font(font, 0)
    obj.set_pos(0, y)
    return obj


def put(obj, text, color):
    obj.set_text(text)
    obj.set_style_text_color(lv.color_hex(color), 0)


def start():
    global root, width, title
    root = wl.ui.get_root()
    root.set_style_bg_color(lv.color_hex(BG), 0)
    root.set_style_bg_opa(255, 0)
    root.set_style_pad_all(0, 0)
    root.set_style_pad_left(12, 0)
    root.set_style_pad_right(12, 0)
    root.set_style_border_width(0, 0)
    root.remove_flag(lv.obj.FLAG.SCROLLABLE)
    wl.ui.set_disable_overlay(True)
    root.update_layout()
    width = root.get_content_width()

    small, medium = wl.ui.FONT.SMALL, wl.ui.FONT.MEDIUM
    title = label(14, wl.ui.FONT.BIG)
    for i in range(9):
        y = (72, 100, 139, 159, 182, 208, 231, 257, 299)[i]
        labels.append(label(y, medium if i in (2, 4, 6) else small))
    draw()
    wl.rpc.register("rex.activity.snapshot", on_snapshot)
    wl.ui.set_grab_input(True)


def end():
    wl.ui.set_grab_input(False)


def draw_limits():
    if not bars:
        for i in range(4):
            y = (117, 156, 225, 274)[i]
            track = bar(root, y, width, RULE)
            fill = bar(track, 0, 0, PROVIDERS[i // 2])
            bars.append((track, fill, label(y + 6, wl.ui.FONT.SMALL)))

    put(title, "Limits", TEXT)
    put(labels[0], "Codex", PROVIDERS[0])
    put(labels[4], "Claude", PROVIDERS[1])
    values = snapshot.get("limits")
    ages = snapshot.get("usage_age", ("", ""))
    put(labels[3], ages[0], MUTED)
    put(labels[6], ages[1], MUTED)
    labels[8].set_text("")
    for i in range(4):
        track, fill, reset = bars[i]
        caption = labels[(1, 2, 5, 7)[i]]
        if values and values[i]:
            text, used, reset_time = values[i]
            put(caption, text, PROVIDERS[i // 2])
            fill.set_size(width if used >= 100 else (used * width + 50) // 100, 4)
            track.remove_flag(lv.obj.FLAG.HIDDEN)
            put(reset, reset_time, MUTED)
        else:
            put(caption, "" if i % 2 else ("Unavailable" if values else "Loading..."), MUTED)
            track.add_flag(lv.obj.FLAG.HIDDEN)
            reset.set_text("")


def draw():
    if limits:
        draw_limits()
        return
    put(title, "Rex", TEXT)
    for track, fill, reset in bars:
        track.add_flag(lv.obj.FLAG.HIDDEN)
        reset.set_text("")
    summary, attention, agents = snapshot["activity"]
    put(labels[0], summary[0], COLORS[summary[1]])
    put(labels[1], attention[0], COLORS[attention[1]])
    start, total = snapshot["scroll"]
    last = len(agents) - 3
    row = offset - start
    row = 0 if row < 0 or last < 0 else last if row > last else row
    for i in range(3):
        name, status, ink = agents[row + i] if row + i < len(agents) else ("", "", 0)
        put(labels[2 + 2 * i], name, TEXT)
        put(labels[3 + 2 * i], status, COLORS[ink])
    note = "Reconnecting..." if stale else ""
    if total > 3 and not stale:
        note = "{}-{} of {}".format(start + row + 1, start + row + 3, total)
    elif snapshot.get("link") == "partial" and not stale:
        note = "Limited data"
    put(labels[8], note, MUTED)


def on_snapshot(ctx, data):
    global snapshot, last_reply, stale, offset, next_poll
    try:
        total = data["scroll"][1]
        if offset > total - 3:
            offset = total - 3 if total > 3 else 0
        if data != snapshot or stale:
            snapshot = data
            stale = False
            draw()
        last_reply = wl.time.get_elapsed()
        next_poll = last_reply + 4
    except Exception:
        stale = True
        wl.rpc.send_error(ctx, -32602, "Invalid Rex snapshot")
        return
    wl.rpc.send_response(ctx, True)


def on_event(kind, index, value):
    global limits, held, offset, stale
    if kind == wl.EVENT.ENCODER and index == 0 and not limits:
        last = snapshot["scroll"][1] - 3
        last = last if last > 0 else 0
        target = offset + value
        target = 0 if target < 0 else last if target > last else target
        if target != offset:
            offset = target
            try:
                draw()
            except MemoryError:
                stale = True
    if kind != wl.EVENT.BUTTON or index != 1:
        return
    if value == wl.EVENT.BUTTON_UP:
        held = False
    elif value == wl.EVENT.BUTTON_DOWN and not held:
        held = True
        limits = not limits
        font = wl.ui.FONT
        first, other = (font.MEDIUM, font.SMALL) if limits else (font.SMALL, font.MEDIUM)
        labels[0].set_style_text_font(first, 0)
        for i in (2, 6):
            labels[i].set_style_text_font(other, 0)
        x = 76 if limits else 0
        labels[3].set_pos(x, 77 if limits else 159)
        labels[6].set_pos(x, 187 if limits else 231)
        draw()


def update():
    global next_poll, stale
    now = wl.time.get_elapsed()
    if now >= next_poll:
        next_poll = now + 11
        wl.rpc.send_notify("rex.activity.request", {"offset": offset})
    if not stale and now - last_reply >= 12:
        stale = True
        if not limits:
            draw()
