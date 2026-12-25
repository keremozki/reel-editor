"""Raw talking take in, edited vertical reel out.

  reel.py prep VIDEO [--name N]   transcribe; write jobs/N/script.md and a starter plan.json
  reel.py cuts N                  show what the plan keeps and removes (no rendering)
  reel.py render N [--preview]    write jobs/N/final.mp4 (or preview.mp4)
  reel.py check N [--preview]     listen to the result again and compare it with the plan
  reel.py library [FOLDER ...]    list the B-roll library; picture sheets for files not described yet
  reel.py rules                   check RULES.md limits
"""
import argparse, ctypes, difflib, json, os, re, subprocess, sys, wave
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent
SR = 48000
HOP = 480  # 10 ms


def full_speed(handle=None):
    """On battery, Windows slows background processes to a crawl (seconds become minutes). Opt out."""
    if os.name != "nt": return
    k = ctypes.WinDLL("kernel32"); k.GetCurrentProcess.restype = ctypes.c_void_p
    state = (ctypes.c_ulong * 3)(1, 1, 0)  # version, control execution speed, throttling off
    k.SetProcessInformation(ctypes.c_void_p(int(handle) if handle else k.GetCurrentProcess()), 4,
                            ctypes.byref(state), ctypes.sizeof(state))


def run(cmd, **kw):
    p = subprocess.Popen([str(c) for c in cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    if os.name == "nt": full_speed(p._handle)
    out, err = p.communicate()
    if p.returncode:
        sys.exit(f"{cmd[0]} failed:\n{err.decode('utf8', 'replace')[-2500:]}")
    return subprocess.CompletedProcess(cmd, 0, out, err)


def load_json(p): return json.loads(Path(p).read_text(encoding="utf8"))


def save_json(p, d): Path(p).write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf8")


def job_dir(name):
    d = ROOT / "jobs" / name
    if not (d / "plan.json").exists():
        sys.exit(f"No job called '{name}'. Run prep first.")
    return d


def settings(plan=None):
    mine = ROOT / "settings.local.json"      # your own names and folders, never committed
    cfg = {**load_json(ROOT / "settings.json"), **(load_json(mine) if mine.exists() else {}), **((plan or {}).get("settings") or {})}
    if not .5 <= cfg["speed"] <= 2: sys.exit("speed must be between 0.5 and 2.")
    # Speeding up = taking fewer source frames per second and playing them at the normal rate. Everything is planned
    # at "fps" (source time) and shown at "out_fps", so cuts, captions and B-roll all speed up together.
    cfg["out_fps"] = cfg["fps"]; cfg["fps"] = round(cfg["fps"] / cfg["speed"], 6); return cfg


def read_audio(path, rate=SR, extra=()):
    # first_pts=0 keeps sound aligned with the picture when the audio track starts late
    raw = run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:a:0", "-af",
               ",".join([*extra, "aresample=async=1:first_pts=0"]),
               "-f", "f32le", "-ac", "1", "-ar", rate, "-"]).stdout
    return np.frombuffer(raw, np.float32)


def probe(path):
    d = json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path]).stdout)
    v = [s for s in d["streams"] if s["codec_type"] == "video"]
    if not v or not any(s["codec_type"] == "audio" for s in d["streams"]):
        sys.exit("The file needs both picture and sound.")
    return {"duration": float(d["format"]["duration"]), "transfer": v[0].get("color_transfer", "")}


def speech_chunks(a, rate):
    """Stretches between pauses. Given a whole take, Whisper silently drops repeated lines, which are exactly
    the mistakes we need to see. Given one stretch at a time it cannot."""
    env = envelope(np.repeat(a, SR // rate)); n = len(a) / rate
    edges = [(s + e) / 2 for s, e in find_pauses(env, [], .4)]
    cuts = [0.0] + [x for x in edges if 0 < x < n] + [n]
    # fast talkers leave no pauses, and long stretches get skipped too: split those at the quietest moment
    smooth = np.convolve(env, np.ones(9) / 9, "same"); i = 0
    while i + 1 < len(cuts):
        s, e = cuts[i], cuts[i + 1]
        if e - s > 12:
            lo, hi = s + (e - s) * .3, s + (e - s) * .7
            cuts.insert(i + 1, float(int(lo * 100) + int(np.argmin(smooth[int(lo * 100):int(hi * 100)]))) / 100)
        else: i += 1
    return [(s, e) for s, e in zip(cuts, cuts[1:]) if e - s > .15]


def transcribe(audio16, model, names=()):
    from faster_whisper import WhisperModel
    opts = dict(device="cpu", compute_type="int8", cpu_threads=6)
    try: m = WhisperModel(model, local_files_only=True, **opts)
    except Exception: m = WhisperModel(model, **opts)  # first use of a model downloads it
    # written as normal sentences, because a bare list of names makes Whisper stop using punctuation
    hint = f"Okay, so today I'm talking about {', '.join(names)}. Yeah, that's it. Let's go." if names else None

    def listen(s, e, hint):
        segs, _ = m.transcribe(audio16[int(s * 16000):int(e * 16000)], beam_size=5, word_timestamps=True,
                               condition_on_previous_text=False, temperature=[0, .4], hotwords=hint)
        res = []
        for g in segs:
            if g.no_speech_prob > .6 and g.avg_logprob < -.7: continue  # invented words over silence
            if re.fullmatch(r"\W*(thanks|thank you) for watching\W*", g.text.lower()) and g.avg_logprob < -.4: continue
            for w in g.words:
                if not w.word.strip() or w.start >= e - s: continue
                a = float(w.start) + s; b = min(float(w.end), e - s, float(w.start) + 1.2) + s  # no word lasts longer
                if res and not w.word.startswith(" "):   # "B" + "-roll", "four" + "-part"
                    res[-1]["w"] += w.word.strip(); res[-1]["e"] = round(b, 2)
                else: res.append({"s": round(a, 2), "e": round(b, 2), "w": w.word.strip()})
        return res
    out = [w for s, e in speech_chunks(audio16, 16000) for w in listen(s, e, hint)]
    # Whisper can skip a whole sentence without a warning. Wherever there is speech but no words, listen again.
    env = envelope(np.repeat(audio16, SR // 16000)); total = len(audio16) / 16000
    for s, e in find_unheard(env, out, find_pauses(env, out, .3), join=.4):
        if e - s < .7: continue
        s, e = max(0, s - .15), min(total, e + .15)
        found = [w for w in listen(s, e, None)
                 if not any(o["s"] < (w["s"] + w["e"]) / 2 < o["e"] for o in out)]
        out = sorted(out + found, key=lambda w: w["s"])
    return out


# ---------- finding silence ----------

def envelope(a):
    n = len(a) // HOP
    return 10 * np.log10((a[:n * HOP].reshape(-1, HOP).astype(float) ** 2).mean(1) + 1e-10)


def runs(mask):
    d = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    return list(zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)))


def local_levels(env):
    """Speech and background level around each moment, so clips recorded at different volumes both work."""
    step, half = 50, 400
    at = np.arange(0, len(env), step)
    win = [env[max(0, i - half):i + half] for i in at]
    x = np.arange(len(env))
    return (np.interp(x, at, [np.percentile(w, 90) for w in win]),
            np.interp(x, at, [np.percentile(w, 5) for w in win]))


def find_pauses(env, words, min_pause):
    speech, floor = local_levels(env)
    thr = np.minimum(np.maximum(speech - 26, floor + 6), speech - 12)
    quiet = env < thr
    mids = [(w["s"] + w["e"]) / 2 * 100 for w in words]
    # a breath or click between two quiet stretches belongs to the pause
    for a, b in runs(~quiet):
        if b - a <= 35 and 0 < a and b < len(env) and not any(a - 5 <= m <= b + 5 for m in mids) \
                and env[a:b].max() < speech[a] - 10:
            quiet[a:b] = True
    return [(float(a) / 100, float(b) / 100) for a, b in runs(quiet) if b - a >= min_pause * 100]


def find_unheard(env, words, pauses, join=.08):
    """Loud stretches Whisper wrote no word for: often a stumble it silently skipped."""
    speech, _ = local_levels(env)
    loud = env > speech - 15
    for w in words:
        loud[max(0, int(w["s"] * 100) - 10):int(w["e"] * 100) + 10] = False
    for s, e in pauses:
        loud[int(s * 100):int(e * 100)] = False
    loud = loud.copy()
    for a, b in runs(~loud):           # join pieces separated by tiny dips
        if b - a <= join * 100 and a > 0 and b < len(loud) and not any(a <= (w["s"] + w["e"]) * 50 < b for w in words):
            loud[a:b] = True
    return [(float(a) / 100, float(b) / 100) for a, b in runs(loud) if b - a >= 25]


# ---------- plan -> cuts ----------

def ranges(items):
    return [(x, x) if isinstance(x, int) else (x[0], x[1]) for x in items or []]


def dropped_ids(plan, n):
    out = set()
    for a, b in ranges(plan.get("drop")):
        if not 0 <= a <= b < n:
            sys.exit(f"plan.json: drop range {a}-{b} does not exist (words are 0-{n - 1}).")
        out |= set(range(a, b + 1))
    return out


def quietest(env, t0, t1):
    a = max(0, int(t0 * 100)); b = max(a + 1, min(len(env), int(t1 * 100) + 1))
    if a >= len(env): return len(env) / 100
    return (a + int(np.argmin(env[a:b]))) / 100


def boundary(env, words, i):
    """Best place to cut between word i-1 and word i."""
    if i <= 0: return 0.0
    if i >= len(words): return len(env) / 100
    lo, hi = words[i - 1]["e"], words[i]["s"]
    return quietest(env, min(lo, hi) - .08, max(lo, hi) + .08)


def compute_keep(words, env, plan, cfg, total):
    """Kept stretches as [first_frame, end_frame) in the source, at the output frame rate."""
    fps, pad = cfg["fps"], cfg["pad"]
    drop = dropped_ids(plan, len(words))
    if len(drop) == len(words): sys.exit("The plan removes every word.")
    pauses = find_pauses(env, words, cfg["min_pause"])
    hold = {int(k): float(v) for k, v in (plan.get("hold_pause") or {}).items()}
    gone = []
    for s, e in pauses:
        before = [i for i, w in enumerate(words) if (w["s"] + w["e"]) / 2 < (s + e) / 2]
        after = before[-1] if before else -1
        want = min(hold.get(after, 2 * pad), e - s)
        a = 0.0 if s <= .02 else s + want / 2
        b = total if e >= len(env) / 100 - .02 else e - want / 2
        if b == total: a = min(s + cfg["tail"], total)
        if b > a: gone.append((a, b))
    i = 0
    while i < len(words):
        if i in drop:
            j = i
            while j + 1 in drop: j += 1
            gone.append((boundary(env, words, i), total if j + 1 == len(words) else boundary(env, words, j + 1)))
            i = j
        i += 1
    gone += [tuple(x) for x in plan.get("drop_time") or []]
    mask = np.ones(int(total * fps), bool)
    for a, b in gone:
        mask[max(0, int(np.ceil(a * fps - 1e-6))):max(0, int(np.floor(b * fps + 1e-6)))] = False
    keep = []
    for a, b in runs(mask):
        has_word = any(k not in drop and a <= (w["s"] + w["e"]) / 2 * fps < b for k, w in enumerate(words))
        # slivers left between two cuts would flash on screen
        if has_word or b - a >= .3 * fps: keep.append((int(a), int(b)))
    if not keep: sys.exit("The plan leaves nothing to show.")
    return keep, drop


def out_words(words, keep, drop, fps):
    """Kept words with their times in the finished video."""
    offs = np.concatenate([[0], np.cumsum([b - a for a, b in keep])]) / fps
    res, last = [], 0
    for i, w in enumerate(words):
        if i in drop: continue
        m = (w["s"] + w["e"]) / 2
        # Whisper sometimes times a word inside the pause next to it: use the nearest kept stretch
        seg = min(range(last, len(keep)), key=lambda k: max(keep[k][0] / fps - m, m - keep[k][1] / fps, 0))
        A, B = keep[seg][0] / fps, keep[seg][1] / fps
        s = min(max(w["s"], A), B - .1); e = max(min(w["e"], B), s + .1)
        s, e = float(s - A + offs[seg]), float(e - A + offs[seg])
        if res: s = max(s, res[-1]["s"]); e = max(e, s + .05)
        res.append({"id": i, "seg": seg, "w": w["w"], "s": s, "e": e,
                    "moved": max(A - m, m - B, 0) > .6}); last = seg
    return res


# ---------- captions ----------

def caption_groups(ow, plan, cfg):
    cap = plan.get("captions") or {}
    fix = {int(k): v for k, v in (cap.get("fix") or {}).items()}
    brk = set(cap.get("break_after") or [])
    hide = {i for a, b in ranges(cap.get("hide")) for i in range(a, b + 1)}
    title = plan.get("title")
    if title: ow = [w for w in ow if w["s"] >= title["end"] * cfg["speed"]]      # the title replaces the captions under it
    groups, cur = [], []

    def flush():
        if cur: groups.append(cur.copy()); cur.clear()
    for k, w in enumerate(ow):
        text = fix.get(w["id"], w["w"])
        if w["id"] in hide:
            flush(); continue
        if not text: continue          # "" = already covered by a neighbour's fix
        if cur:
            length = len(" ".join(x["t"] for x in cur)) + 1 + len(text)
            if len(cur) >= cfg["caption_words"] or length > cfg["caption_chars"] or w["s"] - cur[-1]["e"] > .35: flush()
        cur.append({**w, "t": text})
        if text[-1] in ".?!,;:" or w["id"] in brk: flush()
    flush()
    res = []
    for g in groups:
        t = " ".join(x["t"] for x in g).rstrip(".,;:")
        res.append({"s": g[0]["s"], "e": g[-1]["e"], "t": t.upper() if cfg["caption_upper"] else t})
    for g, nxt in zip(res, res[1:] + [None]):
        g["e"] = g["e"] + .15 if nxt is None or nxt["s"] - g["e"] > .4 else nxt["s"]
        if nxt: g["e"] = min(g["e"], nxt["s"])
    return [g for g in res if g["e"] > g["s"]]


def ass_time(t):
    c = max(0, round(t * 100))
    return f"{c // 360000}:{c // 6000 % 60:02d}:{c // 100 % 60:02d}.{c % 100:02d}"


def write_ass(path, groups, cfg, title=None):
    W, H = cfg["width"], cfg["height"]; k = W / 1080
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: C,{cfg['caption_font']},{cfg['caption_size'] * k:.0f},&H00FFFFFF,&H00FFFFFF,&H70000000,&H80000000,-1,0,0,0,100,100,0,0,1,{4 * k:.1f},{3 * k:.1f},5,{100 * k:.0f},{100 * k:.0f},0,1
Style: T,{cfg['title_font']},{cfg['title_size'] * k:.0f},&H00FFFFFF,&H00FFFFFF,&H70000000,&H80000000,0,0,0,0,{cfg['title_stretch']},100,0,0,1,{4 * k:.1f},{3 * k:.1f},5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    clean = lambda t: t.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")
    pos = f"{{\\pos({W // 2},{int(H * cfg['caption_y'])})\\blur{4 * k:.1f}}}"
    if title:       # one event per line, so the line spacing is ours and not the font's
        lines = title["text"].split("\n"); y = title.get("y", cfg["title_y"]) * H; gap = cfg["title_line"] * k
        head += "".join(f"Dialogue: 1,{ass_time(0)},{ass_time(title['end'] * cfg['speed'])},T,,0,0,0,,{{\\pos({W // 2},{y + (i - (len(lines) - 1) / 2) * gap:.0f})\\blur{4 * k:.1f}}}{clean(t)}\n"
                        for i, t in enumerate(lines))
    Path(path).write_text(head + "".join(
        f"Dialogue: 0,{ass_time(g['s'])},{ass_time(g['e'])},C,,0,0,0,,{pos}{clean(g['t'])}\n" for g in groups), encoding="utf8")


# ---------- sound ----------

def cut_audio(a, keep, fps):
    f, out = int(.006 * SR), []
    for s, e in keep:
        i, j = round(s * SR / fps), round(e * SR / fps)
        x = np.zeros(j - i); src = a[i:j]; x[:len(src)] = src
        x[:f] *= np.linspace(0, 1, f); x[-f:] *= np.linspace(1, 0, f)  # no clicks at the joins
        out.append(x)
    return np.concatenate(out)


def level_voice(y, ow, cfg):
    """Bring every phrase to the same loudness (quiet and loud clips end up even)."""
    env = envelope(y); phrases, cur = [], []
    for w in ow:
        if cur and (w["seg"] != cur[-1]["seg"] or w["s"] - cur[-1]["e"] > .28 or w["s"] - cur[0]["s"] > 2.6):
            phrases.append(cur); cur = []
        cur.append(w)
    if cur: phrases.append(cur)
    lev = []
    for p in phrases:
        x = env[int(p[0]["s"] * 100):int(p[-1]["e"] * 100) + 1]
        if not len(x): continue
        x = x[x > x.max() - 22]
        lev.append((p[0]["s"], p[-1]["e"], 10 * np.log10((10 ** (x / 10)).mean())))
    target = np.median([l for *_, l in lev]); xs, gs = [], []
    for s, e, l in lev:
        g = float(np.clip(target - l, -cfg["voice_max_cut_db"], cfg["voice_max_boost_db"]))
        xs += [s, max(e, s + .02)]; gs += [g, g]
    g = np.interp(np.arange(len(env) + 1) / 100, xs, gs)
    g = np.convolve(np.pad(g, 6, mode="edge"), np.ones(13) / 13, "valid")
    g = np.interp(np.arange(len(y)) / HOP, np.arange(len(g)), g)
    before = [l for *_, l in lev]
    return y * 10 ** (g / 20), (max(before) - min(before))


def write_wav(path, y):
    peak = np.abs(y).max() or 1
    y = y / peak * .7
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((y * 32767).astype("<i2").tobytes())


def loudness(path, target):
    err = run(["ffmpeg", "-hide_banner", "-i", path, "-vn", "-af",
               f"loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"]).stderr.decode("utf8", "replace")
    return json.loads(err[err.rindex("{"):err.rindex("}") + 1])


# ---------- commands ----------

def load_job(name):
    d = job_dir(name); plan = load_json(d / "plan.json"); cfg = settings(plan)
    info = load_json(d / "info.json"); words = load_json(d / "words.json")
    a = read_audio(info["source"], extra=["highpass=f=75"])
    env = envelope(a); keep, drop = compute_keep(words, env, plan, cfg, info["duration"])
    return d, plan, cfg, info, words, a, env, keep, drop


def repeats(words):
    """Hints only: places where the same words come back soon after."""
    t = [re.sub(r"[^a-z0-9']", "", w["w"].lower()) for w in words]; hints, i = [], 0
    while i < len(t):
        best = None
        for j in range(i + 1, min(i + 26, len(t))):
            k = 0
            while i + k < j and j + k < len(t) and t[i + k] == t[j + k] and t[i + k]: k += 1
            if (k >= 3 or (k == 2 and j - i <= 8) or (k >= 1 and j == i + k)) and (not best or k > best[1]): best = (j, k)
        if best:
            j, k = best
            hints.append(f"words {i}-{j - 1} may be a false start of {j}-{j + k - 1} (\"{' '.join(w['w'] for w in words[j:j + k])}\")")
            i = j
        else: i += 1
    return hints


def cmd_prep(o):
    src = Path(o.video).resolve()
    if not src.exists(): sys.exit(f"No such file: {src}")
    name = o.name or re.sub(r"[^A-Za-z0-9_-]+", "-", src.stem).strip("-") or "reel"
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name): sys.exit("Use only letters, numbers, - and _ in --name.")
    d = ROOT / "jobs" / name
    if (d / "plan.json").exists() and not o.force: sys.exit(f"Job '{name}' exists. Pick another --name, or --force to start over.")
    info = {"source": str(src), **probe(src)}; cfg = settings()
    words = transcribe(read_audio(src, 16000), o.model or cfg["model"], cfg["names"])
    if not words: sys.exit("No speech found.")
    d.mkdir(parents=True, exist_ok=True)
    save_json(d / "info.json", info); save_json(d / "words.json", words)
    save_json(d / "plan.json", {"drop": [], "drop_time": [], "hold_pause": {}, "captions": {"fix": {}, "break_after": [], "hide": []}, "broll": [], "settings": {}})
    env = envelope(read_audio(src, extra=["highpass=f=75"]))
    pauses = find_pauses(env, words, cfg["min_pause"]); unheard = find_unheard(env, words, pauses)
    L = [f"# {name}: {info['duration']:.1f}s, {len(words)} words", ""]; line = []
    for i, w in enumerate(words):
        if not line: line = [f"{w['s']:6.1f}s "]
        line.append(f"{i}:{w['w']}")
        nxt = words[i + 1]["s"] if i + 1 < len(words) else info["duration"]
        gap = [e - s for s, e in pauses if (w["s"] + w["e"]) / 2 <= (s + e) / 2 < nxt + .1]
        if gap: line.append(f"[pause {max(gap):.1f}s]")
        if gap or w["w"][-1] in ".?!" or len(line) > 16 or i + 1 == len(words): L.append(" ".join(line)); line = []
    L += ["", "## Possible restarts (hints, judge them yourself)"] + ([f"- {h}" for h in repeats(words)] or ["- none"])
    L += ["", "## Sound with no words (maybe a stumble Whisper skipped; use drop_time to cut)"]
    L += [f"- {s:.2f}-{e:.2f}s" for s, e in unheard] or ["- none"]
    (d / "script.md").write_text("\n".join(L) + "\n", encoding="utf8"); print("\n".join(L)); print(f"\nJob folder: {d}")


def cmd_cuts(o):
    d, plan, cfg, info, words, a, env, keep, drop = load_job(o.name)
    n = sum(b - a_ for a_, b in keep) / cfg["out_fps"]
    print(f"{info['duration']:.1f}s -> {n:.1f}s, {len(keep) - 1} cuts{', speed ' + str(cfg['speed']) + 'x' if cfg['speed'] != 1 else ''}\n\nKEPT:")
    ow = out_words(words, keep, drop, cfg["fps"])
    for s, (a_, b) in enumerate(keep):
        print(f"  {a_ / cfg['fps']:6.2f}-{b / cfg['fps']:6.2f}  {' '.join(w['w'] for w in ow if w['seg'] == s) or '(no words)'}")
    print("\nREMOVED WORDS:")
    for a_, b in ranges(plan.get("drop")): print(f"  {a_}-{b}  {' '.join(w['w'] for w in words[a_:b + 1])}")
    far = [f"{w['id']}:{w['w']}" for w in ow if w["moved"]]
    if far: print("\nCHECK, these words were timed well inside a cut:", ", ".join(far))
    if plan.get("broll"):
        import broll
        items, notes = broll.timeline(plan, ow, keep, cfg)
        print("\nB-ROLL:", *broll.describe(items, cfg["out_fps"]), sep="\n")
        if notes: print("\nLOOK AT:", *[f"  {x}" for x in notes], sep="\n")


def cmd_library(o):
    import broll
    cfg = settings(); lib = broll.scan([os.path.expanduser(f) for f in cfg["library"] + o.folder], cfg["library_skip"])
    here = [x for x in lib if Path(x["path"]).is_file()]
    for x in here:
        if x["about"]: print(f"{x['id']:4} {x['kind']:5} {x['w']}x{x['h']}{' %.0fs' % x['seconds'] if 'seconds' in x else ''}  {x['about']}")
    new = [x for x in here if not x["about"]]
    if new:
        print(f"\n{len(new)} files have no description. Look at these, then fill in \"about\" in library.json:")
        print(*broll.sheets(new, ROOT / "sheets"), sep="\n")


def cmd_render(o):
    d, plan, cfg, info, words, a, env, keep, drop = load_job(o.name)
    if o.preview:
        cfg = {**cfg, "width": 540, "height": 960}
    fps, shown, W, H = cfg["fps"], cfg["out_fps"], cfg["width"], cfg["height"]
    ow = out_words(words, keep, drop, fps)
    write_ass(d / "captions.ass", caption_groups(ow, plan, cfg), cfg, plan.get("title"))
    y, spread = level_voice(cut_audio(a, keep, fps), ow, cfg); write_wav(d / "voice.wav", y)
    if cfg["speed"] != 1:      # faster, same pitch
        run(["ffmpeg", "-y", "-v", "error", "-i", "voice.wav", "-af", f"atempo={cfg['speed']}", "voice-fast.wav"], cwd=d); os.replace(d / "voice-fast.wav", d / "voice.wav")
    m = loudness(d / "voice.wav", cfg["loudness_lufs"])
    # phone HDR would look washed out if it were just converted
    hdr = "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=mobius:param=0.6:peak=5:desat=0,zscale=t=bt709:m=bt709:r=tv," \
        if info["transfer"] in ("arib-std-b67", "smpte2084") else ""
    layers = []; graph, last = "", "base"
    if plan.get("broll"):
        import broll
        layers = broll.make_layers(broll.timeline(plan, ow, keep, cfg)[0], d, cfg)
        graph, last, layers = broll.overlay_graph(layers, cfg, 2)
    pick = "+".join(f"between(n,{s},{e - 1})" for s, e in keep)
    (d / "filter.txt").write_text(
        f"[0:v:0]fps={fps}:start_time=0,tpad=stop_mode=clone:stop_duration=1,select='{pick}',setpts=N/({fps}*TB),"
        f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=bicubic:out_range=tv,crop={W}:{H},{hdr}format=yuv420p,setsar=1[base];{graph}[{last}]ass=captions.ass:fontsdir=../../fonts,setpts=N/({shown}*TB)[v];"
        f"[1:a]loudnorm=I={cfg['loudness_lufs']}:TP=-1.5:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
        f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true,"
        f"aresample={SR},aformat=channel_layouts=stereo,apad[a]", encoding="utf8")
    out = d / ("preview.mp4" if o.preview else "final.mp4"); frames = sum(e - s for s, e in keep)
    run(["ffmpeg", "-y", "-v", "error", "-i", info["source"], "-i", "voice.wav", *[a for l in layers for a in ("-i", l)], "-/filter_complex", "filter.txt",
         "-map", "[v]", "-map", "[a]", "-r", shown, "-frames:v", frames, "-c:v", "libx264", "-preset", "veryfast",
         "-crf", 26 if o.preview else 18, "-color_range", "tv", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
         "-c:a", "aac", "-b:a", "192k", "-t", f"{frames / shown:.4f}", "-movflags", "+faststart", out], cwd=d)
    print(f"{out}\n{info['duration']:.1f}s -> {frames / shown:.1f}s, {len(keep) - 1} cuts; "
          f"phrase loudness differed by up to {spread:.0f} dB before levelling")


def norm(t): return re.sub(r"[^a-z0-9' ]", "", t.lower().replace("-", " ")).split()


def cmd_check(o):
    d, plan, cfg, info, words, a, env, keep, drop = load_job(o.name)
    out = d / ("preview.mp4" if o.preview else "final.mp4")
    if not out.exists(): sys.exit("Render first.")
    want = norm(" ".join(w["w"] for w in out_words(words, keep, drop, cfg["fps"])))
    got = norm(" ".join(w["w"] for w in transcribe(read_audio(out, 16000), cfg["model"], cfg["names"])))
    sm = difflib.SequenceMatcher(None, want, got, autojunk=False)
    print(f"Words matching the plan: {sum(b.size for b in sm.get_matching_blocks())}/{len(want)}")
    for tag, i, j, k, l in sm.get_opcodes():
        if tag != "equal":
            print(f"  near \"{' '.join(want[max(0, i - 3):i])}\": planned \"{' '.join(want[i:j])}\", heard \"{' '.join(got[k:l])}\"")
    st = json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", out]).stdout)["streams"]
    print("Length:", ", ".join(f"{s['codec_type']} {float(s['duration']):.2f}s" for s in st))
    m = loudness(out, cfg["loudness_lufs"]); print(f"Loudness: {m['input_i']} LUFS (target {cfg['loudness_lufs']}), peak {m['input_tp']} dB")
    left = [(s, e) for s, e in find_pauses(envelope(read_audio(out)), [], cfg["min_pause"] + .1)]
    print("Pauses left:", ", ".join(f"{s:.1f}-{e:.1f}s" for s, e in left) or "none")
    n = float(st[0]["duration"]); sheet = d / "sheet.jpg"
    run(["ffmpeg", "-y", "-v", "error", "-i", out, "-vf", f"fps={12 / n:.5f},scale=270:-2,tile=6x2", "-frames:v", 1, sheet])
    print("Look at:", sheet)
    if plan.get("broll"):    # start, middle and end of every item
        import broll
        items = broll.timeline(plan, out_words(words, keep, drop, cfg["fps"]), keep, cfg)[0]
        at = [f for x in items for f in (x["s"] + 2, (x["s"] + x["e"]) // 2, x["e"] - 1)]; sheet = d / "broll.jpg"
        run(["ffmpeg", "-y", "-v", "error", "-i", out, "-vf", f"select='{'+'.join(f'eq(n,{f})' for f in at)}',scale=240:-2,tile=9x{-(-len(at) // 9)}",
             "-fps_mode", "vfr", "-frames:v", 1, sheet]); print("Look at:", sheet)


def cmd_rules(o):
    f = ROOT / "RULES.md"
    if not f.exists(): f.write_text((ROOT / "RULES.example.md").read_text(encoding="utf8"), encoding="utf8")
    R = [l for l in f.read_text(encoding="utf8").split("## Rules")[-1].splitlines() if l.startswith("- ")]
    bad = [f"over 200 characters: {l[:60]}..." for l in R if len(l) > 200]
    bad += [f"wrong format: {l[:60]}" for l in R if not re.match(r"- \[(cut|captions|broll|sound|general)\] x\d+ ", l)]
    if len(R) > 30: bad.append("more than 30 rules, retire some")
    print(f"{len(R)}/30 rules"); print("\n".join(bad) or "OK")
    for l in R:
        c = re.search(r"x(\d+)", l)
        if c and int(c[1]) >= 3: print("Turn into code:", l)
    if bad: sys.exit(1)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8"); full_speed()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(required=True)
    q = s.add_parser("prep"); q.add_argument("video"); q.add_argument("--name"); q.add_argument("--model"); q.add_argument("--force", action="store_true"); q.set_defaults(f=cmd_prep)
    q = s.add_parser("cuts"); q.add_argument("name"); q.set_defaults(f=cmd_cuts)
    for n, f in (("render", cmd_render), ("check", cmd_check)):
        q = s.add_parser(n); q.add_argument("name"); q.add_argument("--preview", action="store_true"); q.set_defaults(f=f)
    q = s.add_parser("library"); q.add_argument("folder", nargs="*"); q.set_defaults(f=cmd_library)
    s.add_parser("rules").set_defaults(f=cmd_rules)
    o = p.parse_args(); o.f(o)
