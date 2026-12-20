import queue
import threading
import unicodedata
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, Gio, GLib, Gtk, Pango, PangoCairo

from lookup import Engine, draw_strokes, rasterize

COLUMNS = 5
VISIBLE_ROWS = 5
CARD_SIZE = 75
GAP = 8
INSET = 5
SCROLLBAR_INSET = 16


def grid_span(count):
    return count * CARD_SIZE + (count - 1) * GAP


def load_pinyin():
    path = Path(__file__).resolve().parent / "data" / "pinyin-data" / "pinyin.txt"
    readings = {}
    with path.open(encoding="utf-8") as data:
        for line in data:
            record = line.partition("#")[0].strip()
            if record:
                code, values = record.split(":")
                readings[int(code.removeprefix("U+"), 16)] = tuple(
                    values.strip().split(",")
                )
    return readings


def draw_glyph(area, ctx, width, height, ch):
    # Fallback fonts can have very tall line boxes even for a single dot.
    # Fit the ink inside the allocated space without enlarging punctuation.
    layout = area.create_pango_layout(ch)
    font = layout.get_context().get_font_description().copy()
    font.set_size(24 * Pango.SCALE)
    layout.set_font_description(font)
    ink, _ = layout.get_pixel_extents()
    if not ink.width or not ink.height:
        return
    scale = min(1, (width - 4) / ink.width, (height - 4) / ink.height)
    ctx.translate(width / 2, height / 2)
    ctx.scale(scale, scale)
    ctx.move_to(-ink.x - ink.width / 2, -ink.y - ink.height / 2)
    color = area.get_color()
    ctx.set_source_rgba(color.red, color.green, color.blue, color.alpha)
    PangoCairo.show_layout(ctx, layout)


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="手写查字", resizable=False)
        self.pinyin = load_pinyin()
        self.strokes = []
        self.requests = queue.Queue()
        self.version = 0
        self.counts = None
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.overlay = Adw.ToastOverlay(child=root)
        self.set_content(self.overlay)
        header = Adw.HeaderBar()
        root.append(header)
        self.mode = Gtk.DropDown.new_from_strings(["全部字符", "汉字", "非汉字"])
        self.mode.connect("notify::selected", lambda *_: self.refresh())
        header.pack_end(self.mode)
        self.rare = Gtk.CheckButton(label="显示罕用字", active=False)
        self.rare.set_tooltip_text(
            "默认显示 GB 2312 汉字、Big5 和 JIS 一级汉字及基本多文种平面的非汉字。勾选后搜索完整字库。"
        )
        self.rare.connect("toggled", lambda *_: self.refresh())
        header.pack_start(self.rare)
        body = Gtk.Box(
            spacing=20, margin_top=20, margin_bottom=20, margin_start=20, margin_end=20
        )
        root.append(body)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        body.append(left)
        self.pad = Gtk.DrawingArea(
            content_width=336,
            content_height=336,
            halign=Gtk.Align.CENTER,
            css_classes=["card"],
        )
        self.pad.set_draw_func(self.draw)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self.begin)
        drag.connect("drag-update", self.move)
        drag.connect("drag-end", self.end)
        self.pad.add_controller(drag)
        left.append(self.pad)
        tools = Gtk.Box(spacing=10, homogeneous=True)
        left.append(tools)
        self.undo = Gtk.Button(label="撤销一笔", sensitive=False)
        self.clear = Gtk.Button(label="清空", sensitive=False)
        self.undo.connect("clicked", lambda *_: self.erase(False))
        self.clear.connect("clicked", lambda *_: self.erase(True))
        tools.append(self.undo)
        tools.append(self.clear)
        self.status = Gtk.Label(
            label="正在索引本机字体，可以先写字…", css_classes=["dim-label", "caption"]
        )
        left.append(self.status)
        # The viewport clips card shadows. Leave extra space on the scrollbar side.
        self.grid = Gtk.Grid(
            row_spacing=GAP,
            column_spacing=GAP,
            column_homogeneous=True,
            margin_top=INSET,
            margin_bottom=INSET,
            margin_start=INSET,
            margin_end=SCROLLBAR_INSET,
        )
        self.results = Gtk.ScrolledWindow(
            child=self.grid,
            hscrollbar_policy=Gtk.PolicyType.NEVER,
        )
        # Reserve the same space before the first search populates the grid.
        self.stack = Gtk.Stack(
            width_request=grid_span(COLUMNS) + INSET + SCROLLBAR_INSET,
            height_request=grid_span(VISIBLE_ROWS) + 2 * INSET,
        )
        self.stack.add_child(self.results)
        self.hint = Adw.StatusPage(
            icon_name="edit-find-symbolic",
            title="在左侧写一个字",
            description="每写完一笔更新候选，点击字符即可复制",
        )
        self.stack.add_child(self.hint)
        self.stack.set_visible_child(self.hint)
        body.append(self.stack)
        self.connect("close-request", self.stop)
        threading.Thread(target=self.worker).start()

    def stop(self, *_):
        self.requests.put(None)
        return False

    def worker(self):
        try:
            engine = Engine()
            GLib.idle_add(
                self.ready, engine.total, engine.han, engine.common, engine.common_han
            )
            try:
                while (job := self.requests.get()) is not None:
                    version, pixels, mode, include_rare = job
                    if version == self.version:
                        GLib.idle_add(
                            self.show_result,
                            version,
                            engine.search(pixels, mode, include_rare),
                        )
            finally:
                engine.close()
        except (OSError, RuntimeError, ValueError) as exc:
            GLib.idle_add(
                self.status.set_label,
                f"索引失败，运行 make 后重试 ({exc.errno if isinstance(exc, OSError) else exc})",
            )

    def ready(self, total, han, common, common_han):
        self.counts = {
            False: (common, common_han, common - common_han),
            True: (total, han, total - han),
        }
        self.update_status()

    def update_status(self):
        if self.counts:
            count = self.counts[self.rare.get_active()][self.mode.get_selected()]
            self.status.set_label(
                f"{len(self.strokes)} 笔   ·   检索范围 {count:,} 个字符"
            )

    def draw(self, area, ctx, w, h):
        ctx.scale(w, h)
        color = area.get_color()
        ctx.set_source_rgba(color.red, color.green, color.blue, 0.2)
        ctx.set_line_width(0.004)
        ctx.set_dash([0.02, 0.02])
        for a, b in [
            ((0.5, 0), (0.5, 1)),
            ((0, 0.5), (1, 0.5)),
            ((0, 0), (1, 1)),
            ((0, 1), (1, 0)),
        ]:
            ctx.move_to(*a)
            ctx.line_to(*b)
        ctx.stroke()
        ctx.set_dash([])
        ctx.set_source_rgb(color.red, color.green, color.blue)
        draw_strokes(ctx, self.strokes)

    def begin(self, gesture, x, y):
        self.strokes.append([(x / self.pad.get_width(), y / self.pad.get_height())])
        self.pad.queue_draw()

    def move(self, gesture, dx, dy):
        x, y = self.strokes[-1][0]
        self.strokes[-1].append(
            (x + dx / self.pad.get_width(), y + dy / self.pad.get_height())
        )
        self.pad.queue_draw()

    def end(self, gesture, dx, dy):
        self.move(gesture, dx, dy)
        self.refresh()

    def erase(self, all_strokes):
        del self.strokes[0 if all_strokes else -1 :]
        self.refresh()

    def refresh(self):
        self.pad.queue_draw()
        self.version += 1
        self.update_status()
        self.undo.set_sensitive(bool(self.strokes))
        self.clear.set_sensitive(bool(self.strokes))
        if self.strokes:
            self.requests.put(
                (
                    self.version,
                    rasterize(self.strokes),
                    "AHS"[self.mode.get_selected()],
                    self.rare.get_active(),
                )
            )
        else:
            self.hint.set_title("在左侧写一个字")
            self.stack.set_visible_child(self.hint)

    def show_result(self, version, chars):
        if version != self.version:
            return
        while child := self.grid.get_first_child():
            self.grid.remove(child)
        for i, ch in enumerate(chars):
            code = f"U+{ord(ch):04X}"
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            glyph = Gtk.DrawingArea(content_height=36, vexpand=True)
            glyph.set_draw_func(draw_glyph, ch)
            box.append(glyph)
            readings = self.pinyin.get(ord(ch))
            tooltip = unicodedata.name(ch, code)
            primary = ""
            if readings:
                primary = readings[0] + (" ⁺" if len(readings) > 1 else "")
                tooltip = "、".join(readings) + "\n" + tooltip
            box.append(Gtk.Label(label=primary, css_classes=["caption"]))
            box.append(Gtk.Label(label=code, css_classes=["caption", "dim-label"]))
            button = Gtk.Button(
                child=box,
                css_classes=["card"],
                width_request=CARD_SIZE,
                height_request=CARD_SIZE,
            )
            button.update_property(
                [Gtk.AccessibleProperty.LABEL], [f"{ch} {primary} {code}"]
            )
            button.set_tooltip_text(tooltip)
            button.connect("clicked", self.copy_char, ch)
            self.grid.attach(button, i % COLUMNS, i // COLUMNS, 1, 1)
        self.results.get_vadjustment().set_value(0)
        self.hint.set_title("没有匹配的字符")
        self.stack.set_visible_child(self.results if chars else self.hint)

    def copy_char(self, button, ch):
        self.get_clipboard().set(ch)
        toast = Adw.Toast(
            title=f"已复制 {GLib.markup_escape_text(ch)}   U+{ord(ch):04X}", timeout=1
        )
        self.overlay.add_toast(toast)


def activate(app):
    (app.get_active_window() or Window(app)).present()


if __name__ == "__main__":
    app = Adw.Application(flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.connect("activate", activate)
    app.run()
