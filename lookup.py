import subprocess
from pathlib import Path

import cairo


class Engine:
    def __init__(self):
        self.process = subprocess.Popen(
            [Path(__file__).resolve().with_name("engine")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        self.total, self.han, self.common, self.common_han = self.read()

    def read(self):
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError("检索进程已退出")
        return [int(code) for code in line.split()]

    def search(self, pixels, mode="A", include_rare=True):
        if len(pixels) != 4096 or mode not in ("A", "H", "S"):
            raise ValueError("expected mode and 64×64 grayscale image")
        if not include_rare:
            mode = mode.lower()
        self.process.stdin.write(mode.encode() + pixels)
        self.process.stdin.flush()
        return "".join(map(chr, self.read()))

    def close(self):
        self.process.stdin.close()
        self.process.wait()
        self.process.stdout.close()


def draw_strokes(ctx, strokes):
    ctx.set_line_width(0.037)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    for stroke in strokes:
        ctx.move_to(*stroke[0])
        for point in stroke:
            ctx.line_to(*point)
        ctx.stroke()


def rasterize(strokes):
    surface = cairo.ImageSurface(cairo.FORMAT_A8, 64, 64)
    ctx = cairo.Context(surface)
    ctx.scale(64, 64)
    draw_strokes(ctx, strokes)
    surface.flush()
    return bytes(surface.get_data())
