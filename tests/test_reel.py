import sys, tempfile, unittest
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import reel

CFG = {**reel.settings({"settings": {"speed": 1, "fps": 30}}), "min_pause": .3, "pad": .08, "tail": .25}


def take(spans, total):
    """Fake take: loud noise where someone 'speaks', near silence elsewhere."""
    r = np.random.default_rng(0); a = r.normal(0, .0005, int(total * reel.SR))
    for s, e in spans: a[int(s * reel.SR):int(e * reel.SR)] += r.normal(0, .1, int(e * reel.SR) - int(s * reel.SR))
    return a


def W(*items): return [{"s": s, "e": e, "w": w} for s, e, w in items]


class Cuts(unittest.TestCase):
    words = W((1, 1.4, "one"), (1.4, 2, "two"), (4, 4.5, "three"), (4.5, 5, "four."))
    a = take([(1, 2), (4, 5)], 7)

    def keep(self, plan): return reel.compute_keep(self.words, reel.envelope(self.a), plan, CFG, 7.0)

    def test_pauses_shrink_and_speech_survives(self):
        keep, _ = self.keep({})
        self.assertEqual(len(keep), 2)
        for (a, b), (s, e) in zip(keep, [(1, 2), (4, 5)]):
            self.assertLessEqual(a / 30, s); self.assertGreaterEqual(b / 30, e)
            self.assertLess(s - a / 30, .15); self.assertLess(b / 30 - e, .35)

    def test_drop_removes_line(self):
        keep, drop = self.keep({"drop": [[0, 1]]})
        self.assertEqual([w["w"] for w in reel.out_words(self.words, keep, drop, 30)], ["three", "four."])
        self.assertGreater(keep[0][0] / 30, 3.8)

    def test_hold_pause(self):
        n = lambda k: sum(b - a for a, b in k)
        self.assertAlmostEqual((n(self.keep({"hold_pause": {"1": 1.0}})[0]) - n(self.keep({})[0])) / 30, .84, delta=.08)

    def test_bad_range_and_empty_plan_refused(self):
        for d in ([[2, 9]], [[0, 3]]):
            with self.assertRaises(SystemExit): self.keep({"drop": d})

    def test_sound_and_picture_same_length(self):
        keep, _ = self.keep({})
        self.assertEqual(len(reel.cut_audio(self.a, keep, 30)), sum(b - a for a, b in keep) * reel.SR // 30)

    def test_word_timed_inside_cut_is_not_lost(self):
        words = self.words[:2] + W((3, 3.1, "the")) + self.words[2:]
        keep, drop = reel.compute_keep(words, reel.envelope(self.a), {}, CFG, 7.0)
        ow = reel.out_words(words, keep, drop, 30)
        self.assertEqual(len(ow), 5); self.assertEqual([w["s"] for w in ow], sorted(w["s"] for w in ow))


class Chunks(unittest.TestCase):
    def test_long_stretch_without_pauses_is_split(self):
        a = take([(0, 30)], 30)[::3]
        c = reel.speech_chunks(a, 16000)
        self.assertTrue(all(e - s <= 12 for s, e in c)); self.assertEqual((c[0][0], c[-1][1]), (0, 30))
        self.assertTrue(all(p[1] == q[0] for p, q in zip(c, c[1:])))


class Text(unittest.TestCase):
    def test_captions_never_overlap_and_fix_applies(self):
        ow = [{"id": i, "seg": 0, "w": w, "s": i * .3, "e": i * .3 + .3} for i, w in enumerate("I use cloud code every day, and it works well".split())]
        g = reel.caption_groups(ow, {"captions": {"fix": {"2": "Claude Code", "3": ""}, "hide": [[9, 9]]}}, CFG)
        text = " ".join(x["t"] for x in g)
        self.assertIn("Claude Code", text); self.assertNotIn("cloud", text); self.assertNotIn("well", text)
        for p, q in zip(g, g[1:]): self.assertLessEqual(p["e"], q["s"])
        self.assertTrue(all(len(x["t"]) <= CFG["caption_chars"] for x in g))

    def test_title_replaces_captions_until_it_ends(self):
        ow = [{"id": i, "seg": 0, "w": w, "s": i * .5, "e": i * .5 + .4} for i, w in enumerate("one two three four five six seven eight".split())]
        plan = {"title": {"text": "Line A\nLine B", "end": 2.0}}; g = reel.caption_groups(ow, plan, CFG)
        self.assertEqual(" ".join(x["t"] for x in g), "five six seven eight"); self.assertGreaterEqual(g[0]["s"], 2.0)
        with tempfile.TemporaryDirectory() as t:
            reel.write_ass(Path(t) / "x.ass", g, CFG, plan["title"]); L = [l for l in (Path(t) / "x.ass").read_text(encoding="utf8").splitlines() if ",T,," in l]
        self.assertEqual([l.split("}")[-1] for l in L], ["Line A", "Line B"]); self.assertTrue(all("0:00:02.00" in l for l in L))

    def test_speed_makes_it_shorter_and_keeps_the_title_time(self):
        fast = {**reel.settings({"settings": {"speed": 1.1, "fps": 30}}), "min_pause": .3, "pad": .08, "tail": .25}
        a = take([(0, 4), (6, 10)], 10); env = reel.envelope(a); w = W((0, 3.9, "a"), (6, 9.9, "b"))
        n = [sum(e - s for s, e in reel.compute_keep(w, env, {}, c, 10)[0]) / c["out_fps"] for c in (CFG, fast)]
        self.assertAlmostEqual(n[0] / n[1], 1.1, delta=.02)
        ow = [{"id": i, "seg": 0, "w": str(i), "s": i * 1.05, "e": i * 1.05 + 1} for i in range(5)]
        self.assertEqual(reel.caption_groups(ow, {"title": {"text": "x", "end": 2.0}}, fast)[0]["t"][0], "3")   # 2.0s shown = 2.2s of speech

    def test_restart_hint(self):
        w = W(*[(i, i + 1, x) for i, x in enumerate("it basically did it basically did a full audit".split())])
        self.assertIn("words 0-2", reel.repeats(w)[0])

    def test_quiet_clip_is_levelled(self):
        a = take([(0, 2), (2.5, 4.5)], 5); a[int(2.4 * reel.SR):] *= .4
        ow = [{"id": 0, "seg": 0, "w": "a", "s": 0, "e": 2}, {"id": 1, "seg": 1, "w": "b", "s": 2.5, "e": 4.5}]
        y, _ = reel.level_voice(a, ow, CFG); r = lambda s: y[int(s * reel.SR):int((s + 1) * reel.SR)].std()
        self.assertAlmostEqual(20 * np.log10(r(.5) / r(3)), 0, delta=1)


if __name__ == "__main__": unittest.main()
