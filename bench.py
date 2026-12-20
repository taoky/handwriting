"""Small reproducible retrieval experiment. Coordinates are on a 10×10 pad."""

import statistics
import subprocess
import time

from lookup import Engine, rasterize

# Manually specified strokes, independent of the indexed outlines.
samples = {
    "木": "24 84/51 59/54 36 18/54 77 98",
    "水": "14 44 36 18/51 59 48/84 65/53 77 98",
    "田": "22 29/22 82 89/25 85/52 58/28 88",
    "休": "41 34 15/34 39/44 94/61 69/64 56 38/64 86 98",
    "品": "32 34/32 72 74/34 74/16 19/16 46 49/19 49/66 69/66 96 99/69 99",
    "林": "13 43/21 29/23 15 06/24 46/54 94/71 79/74 56 48/74 87 98",
    "鑫": "51 33/51 73/43 63/34 74/53 55/35 75/26 07/26 47/17 37/18 38/27 29/09 49/76 57/76 97/67 87/68 88/77 79/59 99",
    "∞": "55 33 23 14 15 26 36 64 73 83 94 95 86 76 55",
    "→": "15 95/62 95 68",
    "∑": "82 22 55 28 88",
    "⊕": "51 72 84 86 78 59 38 26 24 32 51/52 58/35 75",
    "π": "13 93/43 36 28/73 78 88",
}


# Approximate the 14 strokes of the reported missed character on a 336px pad.
yu_strokes = [
    [(96, 147), (87, 173), (80, 205), (72, 209)],
    [(91, 174), (104, 175), (155, 170)],
    [(87, 229), (89, 244), (82, 311), (144, 298)],
    [(90, 222), (144, 210), (131, 264), (122, 342), (122, 378), (108, 368), (96, 339)],
    [(109, 247), (116, 236), (122, 239)],
    [(81, 268), (150, 262)],
    [(106, 283), (114, 286)],
    [(217, 144), (229, 160)],
    [(191, 171), (235, 171), (283, 162)],
    [(238, 172), (240, 182), (228, 199), (188, 232), (263, 224)],
    [(267, 207), (282, 238), (275, 240)],
    [(201, 254), (193, 284), (182, 314), (163, 325)],
    [(225, 263), (225, 308)],
    [(253, 258), (250, 304), (250, 336), (261, 340), (313, 340), (312, 321)],
]


# Five strokes with a raised, compact lower component.
hiro_strokes = [
    [(200, 122), (211, 130), (223, 143), (232, 159)],
    [(139, 182), (154, 181), (188, 175), (230, 171), (286, 161)],
    [(139, 182), (137, 199), (135, 236), (126, 270), (117, 298), (100, 334), (73, 364)],
    [
        (210, 236),
        (200, 253),
        (184, 278),
        (172, 295),
        (158, 312),
        (206, 297),
        (248, 284),
        (272, 280),
    ],
    [(275, 258), (285, 276), (297, 298)],
]


# Small, open 口 next to a much taller 合, formerly ranked below Greek letters.
ha_strokes = [
    [(102, 247), (110, 250), (116, 260), (121, 281)],
    [(120, 230), (135, 230), (153, 226), (157, 232), (155, 257), (150, 277)],
    [(137, 277), (157, 278)],
    [(253, 155), (251, 165), (239, 190), (217, 222), (191, 252), (185, 254)],
    [(232, 206), (273, 217), (295, 225), (307, 229)],
    [(228, 266), (241, 266), (267, 262)],
    [(210, 314), (217, 321), (222, 342)],
    [(218, 312), (246, 309), (273, 303), (297, 300), (296, 315), (284, 340)],
    [(244, 352), (269, 351), (287, 346)],
]


def screenshot_samples():
    for char, strokes in [("毓", yu_strokes), ("広", hiro_strokes), ("哈", ha_strokes)]:
        pad = [
            [((x - 45) / 336, (y - 92) / 336) for x, y in stroke] for stroke in strokes
        ]
        yield char, rasterize(pad)


def points(text):
    return [
        [(int(x) / 10, int(y) / 10) for x, y in (p for p in stroke.split())]
        for stroke in text.split("/")
    ]


def evaluate(engine, images, mode):
    times, ranks = [], []
    for char, pixels in images:
        start = time.perf_counter()
        result = engine.search(pixels, mode)
        times.append(1000 * (time.perf_counter() - start))
        rank = result.index(char) + 1 if char in result else 51
        ranks.append(rank)
        print(char, rank if rank <= 50 else ">50", result[:8])
    print(
        "  ".join(
            f"Top-{k} {sum(r <= k for r in ranks)}/{len(ranks)}"
            for k in (1, 10, 20, 50)
        ),
        f"median {statistics.median(times):.1f} ms",
    )


def main():
    start = time.perf_counter()
    engine = Engine()
    print(
        f"{engine.total} characters ({engine.han} Han) in {time.perf_counter() - start:.2f}s"
    )
    try:
        print("Sketches / all")
        evaluate(engine, ((ch, rasterize(points(s))) for ch, s in samples.items()), "A")
        print("Screenshot reconstruction / all")
        evaluate(engine, screenshot_samples(), "A")
        path = subprocess.check_output(
            ["fc-match", "-f", "%{file}", "LXGW WenKai"], text=True
        )
        if "LXGWWenKai" in path:
            from PIL import Image, ImageDraw, ImageFont

            font = ImageFont.truetype(path, 56)
            images = []
            for char in "木水田休品林鑫龘靐麤鱻焱犇淼垚囍曌纛饕餮":
                image = Image.new("L", (64, 64))
                ImageDraw.Draw(image).text(
                    (32, 32), char, font=font, anchor="mm", fill=255
                )
                images.append((char, image.tobytes()))
            print("LXGW WenKai / Han")
            evaluate(engine, images, "H")
    finally:
        engine.close()


if __name__ == "__main__":
    main()
