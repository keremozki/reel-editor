import sys, tempfile, unittest
from pathlib import Path
from PIL import Image
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import broll, reel

CFG = {**reel.settings({"settings": {"speed": 1, "fps": 30}}), "width": 270, "height": 480}
OW = [{"id": i, "seg": 0, "w": f"w{i}", "s": i * .5, "e": i * .5 + .4} for i in range(20)]
KEEP = [(0, 150), (300, 450)]       # finished video: 300 frames, a cut at frame 150


def items(*b, title=None): return broll.timeline({"broll": list(b), "title": title}, OW, KEEP, CFG)
def stat(a, z, **k): return {"words": [a, z], "stat": 62, **k}


def broll_blobs(m):
    """Middle rows of separate squares in a mask."""
    seen = np.zeros_like(m)
    for y, x in zip(*np.nonzero(m)):
        if seen[y, x]: continue
        todo, size = [(y, x)], 0; seen[y, x] = True
        while todo:
            a, b = todo.pop(); size += 1
            for p in ((a + 1, b), (a - 1, b), (a, b + 1), (a, b - 1)):
                if 0 <= p[0] < m.shape[0] and 0 <= p[1] < m.shape[1] and m[p] and not seen[p]: seen[p] = True; todo.append(p)
        if size > 200: yield size


class Timeline(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.p = str(Path(self.t.name) / "a.png"); self.q = str(Path(self.t.name) / "b.png")
        Image.new("RGB", (900, 1600), (200, 40, 40)).save(self.p); Image.new("RGB", (900, 1600), (40, 200, 40)).save(self.q)
    def tearDown(self): self.t.cleanup()

    def test_starts_and_ends_with_the_words(self):
        x = items(stat(4, 6))[0][0]; self.assertEqual((x["s"], x["e"]), (60, 105)); self.assertEqual(x["said"], "w4 w5 w6")

    def test_full_screen_snaps_to_a_nearby_cut_and_neighbour(self):
        a, b = items({"words": [6, 9], "file": self.p}, {"words": [10, 13], "file": self.q})[0]
        self.assertEqual((a["e"], b["s"]), (150, 150))
        a, b = items({"words": [0, 2], "file": self.p}, {"words": [3, 5], "file": self.q})[0]; self.assertEqual(a["e"], b["s"])

    def test_mistakes_are_refused(self):
        for bad in ([stat(1, 4), stat(3, 6)], [stat(50, 60)], [{"words": [1, 3]}], [stat(1, 3, **{"as": "top"})], [{"words": [1, 3], "file": "nope.png"}]):
            with self.assertRaises(SystemExit): items(*bad)

    def test_warnings(self):
        text = " ".join(items({"words": [0, 0], "file": self.p}, {"words": [4, 18], "file": self.p}, title={"end": 2.0})[1])
        for w in ("too short", "opening title", "hides the face", "same thing", "covers"): self.assertIn(w, text)

    def test_icons_may_show_on_both_sides(self):
        self.assertEqual(len(items({"words": [1, 4], "file": self.p, "as": "left"}, {"words": [2, 4], "file": self.q, "as": "right"})[0]), 2)


class Picture(unittest.TestCase):
    def test_grid_fades_most_and_lights_the_few(self):
        g = {"words": [2, 12], "grid": 159, "keep": 3, "fade": 6, "pick": 10, "labels": ["a", "b", "c"]}
        with self.assertRaises(SystemExit): items({**g, "pick": 15})
        x = items(g)[0][0]; self.assertAlmostEqual(x["fade_at"], 2.0, 1); self.assertAlmostEqual(x["pick_at"], 4.0, 1)
        def squares(t, c):
            a = np.asarray(broll.grid_card(x, t, 1080, (198, 241, 53)).convert("RGB")).astype(int)[150:]
            return len([1 for _ in broll_blobs(np.abs(a - c).max(2) < 12)])
        self.assertEqual(squares(1.9, (255, 138, 92)), 159); self.assertEqual(squares(3.9, (255, 138, 92)), 3)
        self.assertEqual(squares(3.9, (47, 49, 55)), 156); self.assertEqual(squares(5, (198, 241, 53)), 3)

    def test_moved_file_keeps_its_number(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t).resolve(); (t / "new").mkdir(); Image.new("RGB", (9, 9)).save(t / "new" / "a.png"); old = broll.LIB; broll.LIB = t / "lib.json"
            try:
                reel.save_json(broll.LIB, [{"id": 7, "path": (t / "a.png").as_posix(), "kind": "still", "w": 9, "h": 9, "about": "x"}])
                lib = broll.scan([t / "new"], [])
            finally: broll.LIB = old
        self.assertEqual([(x["id"], x["about"]) for x in lib], [(7, "x")])

    def test_exact_frames_right_place_right_colour(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t); Image.new("RGB", (900, 1600), (200, 40, 40)).save(t / "red.png")
            reel.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=0x2828C8:s=320x240:r=25:d=3", "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-vf", "scale=out_color_matrix=bt709", t / "blue.mp4"])
            its, _ = items({"words": [4, 6], "file": str(t / "red.png")}, {"words": [12, 15], "file": str(t / "blue.mp4"), "as": "card"})
            g, last, files = broll.overlay_graph(broll.make_layers(its, t, CFG), CFG, 1)
            raw = reel.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=0x808080:s=270x480:r=30:d=10", *[a for f in files for a in ("-i", f)],
                            "-filter_complex", "[0:v]format=yuv420p,setparams=colorspace=bt709:range=tv[base];" + g + f"[{last}]scale=in_color_matrix=bt709:in_range=tv,format=rgb24[o]",
                            "-map", "[o]", "-f", "rawvideo", "-"]).stdout
        v = np.frombuffer(raw, np.uint8).reshape(-1, 480, 270, 3).astype(int); self.assertEqual(len(v), 300)
        mid = v[:, 185, 135]; near = lambda f, c: self.assertLess(abs(mid[f] - c).max(), 9, (f, mid[f]))
        a, b = its
        near(a["s"] - 1, (128, 128, 128)); near(a["s"], (200, 40, 40)); near(a["e"] - 1, (200, 40, 40)); near(a["e"], (128, 128, 128))
        near(b["s"] - 1, (128, 128, 128)); near((b["s"] + b["e"]) // 2, (40, 40, 200)); near(b["e"], (128, 128, 128))
        self.assertLess(abs(v[(b["s"] + b["e"]) // 2, 470, 135] - 128).max(), 9)      # a card leaves the rest of the picture alone


if __name__ == "__main__": unittest.main()
