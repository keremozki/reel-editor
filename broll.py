"""B-roll: clips, pictures, icons and number cards shown over the talking picture, tied to spoken words.

Every item becomes a small video with an exact number of frames, which the final render lays on top.
"""
import ctypes, json, os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from PIL import Image, ImageChops, ImageCms, ImageColor, ImageDraw, ImageFilter, ImageFont, ImageOps
import io
import numpy as np
import pillow_heif
from reel import ROOT, full_speed, load_json, run, save_json

pillow_heif.register_heif_opener()
CLIPS = {".mp4", ".mov", ".m4v", ".webm"}
STILLS = {".png", ".jpg", ".jpeg", ".webp", ".heic", ".heif"}
WAYS = ("full", "card", "left", "right")
LIB = ROOT / "library.json"


def bold(size):
    f = Path("C:/Windows/Fonts/segoeuib.ttf")
    return ImageFont.truetype(str(f if f.exists() else ROOT / "fonts" / "ReelTitle.ttf"), size)


# ---------- library ----------

def media_info(p):
    if p.suffix.lower() in CLIPS:
        d = json.loads(run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-show_format", "-of", "json", p]).stdout)
        s = d["streams"][0]; w, h = s["width"], s["height"]
        if any(abs(int(x.get("rotation", 0))) % 180 == 90 for x in s.get("side_data_list", [])): w, h = h, w
        return {"kind": "clip", "w": w, "h": h, "seconds": round(float(d["format"]["duration"]), 2), "transfer": s.get("color_transfer", "")}
    with Image.open(p) as im:
        w, h = im.size
        if im.getexif().get(0x0112, 1) >= 5: w, h = h, w
    return {"kind": "still", "w": w, "h": h}


def open_still(p):
    im = Image.open(p); icc = im.info.get("icc_profile"); im = ImageOps.exif_transpose(im)
    alpha = im.convert("RGBA").getchannel("A") if im.mode in ("RGBA", "LA", "P", "PA") else None
    rgb = im.convert("RGB")
    if icc:      # iPhone photos use a wider colour space and look dull if it is ignored
        try: rgb = ImageCms.profileToProfile(rgb, ImageCms.ImageCmsProfile(io.BytesIO(icc)), ImageCms.createProfile("sRGB"))
        except ImageCms.PyCMSError: pass
    if alpha is not None: rgb.putalpha(alpha)
    return rgb


def grab(p, t, width):
    raw = run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", p, "-frames:v", 1, "-vf", f"scale={width}:-2", "-f", "image2pipe", "-c:v", "png", "-"]).stdout
    return Image.open(io.BytesIO(raw)).convert("RGB") if raw else Image.new("RGB", (width, width))


def scan(folders, skip):
    lib = load_json(LIB) if LIB.exists() else []
    known = {x["path"]: x for x in lib}; new = max([x["id"] for x in lib], default=0) + 1; bad = []
    for f in folders:
        if not Path(f).exists(): print(f"Not found: {f}"); continue
        for p in sorted(Path(f).rglob("*")) if Path(f).is_dir() else [Path(f)]:
            k = p.resolve().as_posix()
            moved = next((o for o in known if k not in known and Path(o).name == p.name and not Path(o).is_file()), None)
            if moved: known[k] = {**known.pop(moved), "path": k}; continue      # keeps its number and description
            if k in known or p.suffix.lower() not in CLIPS | STILLS or any(s.lower() in k.lower() for s in skip): continue
            try: known[k] = {"id": new, "path": k, **media_info(p), "about": ""}; new += 1
            except (SystemExit, Exception) as e: bad.append(f"{p.name}: {str(e)[:80]}")
    lib = sorted(known.values(), key=lambda x: x["id"]); save_json(LIB, lib)
    if bad: print("Could not read:", *bad, sep="\n  ")
    return lib


def sheets(items, out):
    """Numbered overview pictures, so whoever plans the B-roll can see what each file shows."""
    out.mkdir(exist_ok=True); T, H = 300, 330; made = []
    font = bold(22)

    def tile(x):
        t = Image.new("RGB", (T, H), (70, 90, 110)); p = Path(x["path"])
        ims = [grab(p, x["seconds"] * k, 300) for k in (.1, .5, .85)] if x["kind"] == "clip" else [open_still(p).convert("RGBA")]
        for i, im in enumerate(ims):
            im.thumbnail((T // len(ims) - 4, H - 34)); im = im.convert("RGBA"); t.paste(im, (i * T // len(ims) + 2, 32), im)
        ImageDraw.Draw(t).text((6, 2), f"{x['id']}  {p.stem[:18]}", font=font, fill="white"); return t
    with ThreadPoolExecutor(4) as ex: tiles = list(ex.map(tile, items))
    for n in range(0, len(tiles), 24):
        part = tiles[n:n + 24]; s = Image.new("RGB", (6 * T, -(-len(part) // 6) * H))
        for i, t in enumerate(part): s.paste(t, (i % 6 * T, i // 6 * H))
        made.append(out / f"sheet{n // 24 + 1}.jpg"); s.save(made[-1], quality=85)
    return made


# ---------- plan -> timeline ----------

def find_file(f):
    if isinstance(f, int):
        hit = [x for x in (load_json(LIB) if LIB.exists() else []) if x["id"] == f]
        if not hit: sys.exit(f"broll: no file number {f} in the library.")
        f = hit[0]["path"]
    if not Path(f).is_file(): sys.exit(f"broll: file is gone: {f}")
    return Path(f)


def timeline(plan, ow, keep, cfg):
    """When each item is on screen, in whole frames of the finished video."""
    fps = cfg["fps"]; joins = [int(x) for x in np.cumsum([0] + [b - a for a, b in keep])]; total = joins[-1]
    near = round(.27 * fps); items, notes = [], []
    for n, b in enumerate(plan.get("broll") or [], 1):
        way = b.get("as", "full"); a, z = b["words"]
        if way not in WAYS: sys.exit(f"broll {n}: \"as\" must be one of {', '.join(WAYS)}.")
        if sum(k in b for k in ("file", "stat", "grid")) != 1: sys.exit(f"broll {n}: give one of \"file\", \"stat\" or \"grid\".")
        said = [w for w in ow if a <= w["id"] <= z]
        if not said: sys.exit(f"broll {n}: none of the words {a}-{z} are in the finished video.")
        after = [w["s"] for w in ow if w["id"] > z]
        s = round(said[0]["s"] * fps); e = round((min(said[-1]["e"] + .15, after[0]) if after else total / fps) * fps)
        e = min(total, e + round(b.get("hold", 0) * fps))
        if way == "full":     # a few frames of face between a cut and the B-roll would look like a glitch
            s = min(joins, key=lambda j: abs(j - s)) if min(abs(j - s) for j in joins) <= near else s
            e = min(joins, key=lambda j: abs(j - e)) if min(abs(j - e) for j in joins) <= near else e
        if "grid" in b:      # its two turning points are tied to words as well
            at = {w["id"]: w["s"] for w in ow}
            for k in ("fade", "pick"):
                if not a <= b.get(k, -1) <= z or b[k] not in at: sys.exit(f"broll {n}: \"{k}\" must be a word shown between {a} and {z}.")
            b = {**b, "fade_at": at[b["fade"]] - s / fps, "pick_at": at[b["pick"]] - s / fps}
        items.append({**b, "n": n, "as": "card" if "file" not in b and way == "full" else way, "s": s, "e": e,
                      "said": " ".join(w["w"] for w in said)})
    items.sort(key=lambda x: x["s"])
    for slot in (("full", "card"), ("left",), ("right",)):
        row = [x for x in items if x["as"] in slot]
        for p, q in zip(row, row[1:]):
            if p["e"] > q["s"]: sys.exit(f"broll {p['n']} and {q['n']} are on screen at the same time.")
            if q["s"] - p["e"] <= near and p["as"] == q["as"] == "full": p["e"] = q["s"]
    title = round((plan.get("title") or {}).get("end", 0) * cfg["out_fps"]); used = {}
    for x in items:
        sec = (x["e"] - x["s"]) / fps
        if sec < 1: notes.append(f"broll {x['n']} is on screen only {sec:.1f}s, too short to take in: add words or \"hold\"")
        if x["s"] < title: notes.append(f"broll {x['n']} appears during the opening title")
        if x["as"] == "full" and sec > 5: notes.append(f"broll {x['n']} hides the face for {sec:.1f}s")
        if "file" in x:
            x["path"] = find_file(x["file"]); x["info"] = i = media_info(x["path"])
            a = x.get("from", 0); b = a + sec * x.get("speed", 1)      # different parts of one recording are fine
            for m, a2, b2 in used.setdefault(x["path"], []):
                if i["kind"] == "still" or (a < b2 and a2 < b): notes.append(f"broll {m} and {x['n']} show the same thing")
            used[x["path"]].append((x["n"], a, b))
            left = (i.get("seconds", 1e9) - x.get("from", 0)) / x.get("speed", 1)
            if left < sec: sys.exit(f"broll {x['n']}: needs {sec:.1f}s but the clip has {left:.1f}s left. Lower \"from\", use fewer words or \"speed\" below 1.")
    full = sum(x["e"] - x["s"] for x in items if x["as"] == "full") / total
    if full > .5: notes.append(f"full-screen B-roll covers {full:.0%} of the video")
    return items, notes


def describe(items, fps):
    return [f"  {x['s'] / fps:5.1f}-{x['e'] / fps:4.1f}s  {x['as']:5} {'number ' + str(x['stat']) if 'stat' in x else f"{x['grid']} squares, {x['keep']} stay lit" if 'grid' in x else x['path'].name}  <- \"{x['said']}\"" for x in items]


# ---------- drawing ----------

def ease(t): t = min(max(t, 0), 1); return 1 - (1 - t) ** 3


def pop(i, n, fps):
    """Size and opacity of a card or icon at frame i: quick pop in, quick fade out."""
    a = ease((i + 1) / (.2 * fps)); b = min(1, (n - i) / (.13 * fps))
    return .8 + .2 * a, min(a, b)


def rounded(im, r):
    m = Image.new("L", (im.width * 2, im.height * 2)); ImageDraw.Draw(m).rounded_rectangle((0, 0, m.width - 1, m.height - 1), r * 2, fill=255)
    m = m.resize(im.size, Image.LANCZOS); im = im.convert("RGBA"); im.putalpha(ImageChops.multiply(im.getchannel("A"), m)); return im


def edged(im, W):
    """A thin light edge, otherwise a black app screen has no visible border."""
    ImageDraw.Draw(im).rounded_rectangle((0, 0, im.width - 1, im.height - 1), W * .035, outline=(92, 95, 102, 255), width=max(1, round(W * .003))); return im


def scaled(im, size, cx, cy, k):
    """im drawn at scale k with its middle at (cx, cy). Sub-pixel, so slow zooms do not shake."""
    return im.transform(size, Image.AFFINE, (1 / k, 0, im.width / 2 - cx / k, 0, 1 / k, im.height / 2 - cy / k), Image.BICUBIC)


def cover(im, W, H, focus=(.5, .5)): return ImageOps.fit(im, (W, H), Image.LANCZOS, centering=tuple(focus))


def clip_frames(x, n, fps, w, h, crop):
    """Exactly n frames of a clip as pictures of w x h."""
    i = x["info"]; f = [f"setpts=(PTS-STARTPTS)/{x.get('speed', 1)}", f"fps={fps}"]
    fx, fy = x.get("focus", (.5, .5))
    f += [f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=bicubic", f"crop={w}:{h}:(iw-ow)*{fx}:(ih-oh)*{fy}"] if crop else [f"scale={w}:{h}:flags=bicubic"]
    if i["transfer"] in ("arib-std-b67", "smpte2084"):
        f += ["zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=mobius:param=0.6:peak=5:desat=0,zscale=t=bt709:m=bt709:r=tv"]
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-ss", str(x.get("from", 0)), "-i", str(x["path"]), "-an", "-vf", ",".join(f),
                          "-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if os.name == "nt": full_speed(p._handle)
    im = None
    try:
        for _ in range(n):
            raw = p.stdout.read(w * h * 3)
            if len(raw) == w * h * 3: im = Image.frombuffer("RGB", (w, h), raw)
            if im is None: sys.exit(f"broll: could not read {x['path'].name}")
            yield im
    finally:
        p.stdout.close(); p.kill(); p.wait()


def full_frames(x, n, cfg):
    W, H = cfg["width"], cfg["height"]; i = x["info"]; r = i["w"] / i["h"]; lost = 1 - min(r / (W / H), (W / H) / r)
    # phone screens and wide pictures would lose their edges, so show them whole on a blurred background
    fit = x.get("fit") or ("whole" if lost > .35 or r < .5 else "fill"); clip = i["kind"] == "clip"
    zoom = x.get("zoom", "none" if clip else "in"); most = {"fill": .07, "whole": .03}[fit]

    def k(j):
        t = j / max(1, n - 1); return 1 + most * {"in": t, "out": 1 - t, "none": 0}[zoom]
    if fit == "fill":
        if clip:
            for j, f in enumerate(clip_frames(x, n, cfg["fps"], W, H, True)): yield f if zoom == "none" else scaled(f, (W, H), W / 2, H / 2, k(j))
        else:
            im = cover(open_still(x["path"]).convert("RGB"), round(W * 1.07), round(H * 1.07), x.get("focus", (.5, .5)))
            for j in range(n): yield scaled(im, (W, H), W / 2, H / 2, k(j) / 1.07)
        return
    # screens are full of text: darken the strip behind the captions so they stay readable
    far = np.abs(np.arange(H) / H - cfg["caption_y"]); far = np.clip((far - .03) / .03, 0, 1)
    band = Image.fromarray(np.repeat((255 * (.16 + .84 * far)).astype(np.uint8)[:, None], W, 1)); black = Image.new("RGB", (W, H), (8, 8, 10))
    q = min(W * .9 / i["w"], H * .86 / i["h"]); w, h = round(i["w"] * q / 2) * 2, round(i["h"] * q / 2) * 2
    src = clip_frames(x, n, cfg["fps"], w, h, False) if clip else None
    still = None if clip else open_still(x["path"]).convert("RGB").resize((w, h), Image.LANCZOS); back = None
    for j in range(n):
        im = next(src) if clip else still
        if back is None:
            back = cover(im, W // 8, H // 8).filter(ImageFilter.GaussianBlur(W / 90)).resize((W, H), Image.BICUBIC).point(lambda v: v * .45)
            fg = None
        if clip or fg is None: fg = edged(rounded(im, W * .035), W)
        out = back.convert("RGBA"); out.alpha_composite(scaled(fg, (W, H), W / 2, H / 2, k(j)))
        yield Image.composite(out.convert("RGB"), black, band)


def stat_card(x, t, W, accent):
    """A number that counts up, with a label and, when "of" is given, a progress bar."""
    v = x["stat"]; k = ease(t / .8); w, h = round(W * .72), round(W * (.44 if x.get("of") else .37))
    im = Image.new("RGBA", (w, h), (16, 17, 20, 238)); d = ImageDraw.Draw(im); F = lambda s: bold(round(W * s))
    num = f"{v * k:,.{x.get('decimals', 0)}f}"; full = f"{v:,.{x.get('decimals', 0)}f}"
    text = lambda s: f"{x.get('before', '')}{s}{x.get('after', '')}"
    size = .2
    while F(size).getlength(text(full)) > w * .88: size *= .93
    d.text((w / 2, W * .155), text(num), font=F(size), fill="white", anchor="mm")
    label = x.get("label", ""); size = .052
    while F(size).getlength(label) > w * .88: size *= .93
    d.text((w / 2, W * .295), label, font=F(size), fill=(200, 203, 210), anchor="mm")
    if x.get("of"):
        a, y, b = W * .07, W * .37, w - W * .07; r = W * .011
        d.rounded_rectangle((a, y - r, b, y + r), r, fill=(58, 60, 66))
        d.rounded_rectangle((a, y - r, a + max(2 * r, (b - a) * min(1, v / x["of"]) * k), y + r), r, fill=accent)
    return rounded(im, W * .045)


def grid_card(x, t, W, accent):
    """One square per thing. At "fade" most go dark; at "pick" the few that matter light up."""
    n, few, cols = x["grid"], x["keep"], x.get("cols", 20); rows = -(-n // cols); q = 2      # drawn double size for smooth edges
    w = round(W * .86); pad = W * .045; step = (w - 2 * pad) / cols; top = W * .125; h = round(top + rows * step + pad * .8)
    im = Image.new("RGBA", (w * q, h * q), (16, 17, 20, 242)); d = ImageDraw.Draw(im); rng = np.random.default_rng(7); late = rng.random(n)
    # the lit ones are spread out: one in each equal share of the squares
    lit = {int((i + .5) * n / few + rng.uniform(-.25, .25) * n / few) for i in range(few)}
    mix = lambda a, b, k: tuple(round(u + (v - u) * k) for u, v in zip(a, b)); hot, dim = (255, 138, 92), (47, 49, 55)
    go = ease((t - x["pick_at"]) / .3)
    for i in range(n):
        k = ease((t - .5 * i / n) / .2)
        if k <= 0: continue
        c = mix(hot, accent, go) if i in lit else mix(hot, dim, ease((t - x["fade_at"] - .7 * late[i]) / .3))
        grow = 1 + .3 * go if i in lit else 1; half = step * .38 * k * grow
        cx, cy = pad + (i % cols + .5) * step, top + (i // cols + .5) * step
        d.rounded_rectangle([v * q for v in (cx - half, cy - half, cx + half, cy + half)], half * q * .45, fill=c)
    text = x["labels"][0 if t < x["fade_at"] else 1 if t < x["pick_at"] else 2]; size = .062
    F = lambda s: bold(round(W * s * q))
    while F(size).getlength(text) > (w - 2 * pad) * q: size *= .93
    d.text((w * q / 2, W * .068 * q), text, font=F(size), fill=mix((255, 255, 255), accent, go), anchor="mm")
    return rounded(im.resize((w, h), Image.LANCZOS), W * .045)


def over_frames(x, n, cfg):
    """Card or icon with transparency. Returns its box on screen and its frames."""
    W, H, fps = cfg["width"], cfg["height"], cfg["fps"]; icon = x["as"] in ("left", "right") or bool(x.get("icon")); src = None
    accent = ImageColor.getrgb(cfg["accent"]); draw = {"stat": stat_card, "grid": grid_card}.get(next((k for k in ("stat", "grid") if k in x), None))
    if draw: w, h = draw(x, 9, W, accent).size
    else:
        i = x["info"]; q = min(W * x.get("size", .29 if icon else .84) / i["w"], (W * x.get("size", .29) if icon else H * .53) / i["h"])
        w, h = round(i["w"] * q / 2) * 2, round(i["h"] * q / 2) * 2
        if i["kind"] == "clip": src = clip_frames(x, n, fps, w, h, False)
        else: still = open_still(x["path"]).resize((w, h), Image.LANCZOS)
    m = round(W * .04); size = (w + 2 * m, h + 2 * m)
    cx = W * {"left": .19, "right": .81}.get(x["as"], .5); cy = H * x.get("y", .3 if icon else .185 if draw else .385)

    def frames():
        base = None
        for j in range(n):
            if draw: im = draw(x, j / fps, W, accent)
            elif src: im = rounded(next(src), W * .035)
            else: im = base or (rounded(still, w * .22) if icon else edged(rounded(still, W * .035), W))
            if base is None or src or draw:
                base = im; full = Image.new("RGBA", size); full.paste(im, (m, m))
                sh = Image.new("RGBA", size); sh.putalpha(full.getchannel("A").filter(ImageFilter.GaussianBlur(m / 3)).point(lambda v: v * .5))
                full = Image.alpha_composite(ImageChops.offset(sh, 0, m // 6), full)
            k, o = pop(j, n, fps); f = full if k == 1 else scaled(full, size, size[0] / 2, size[1] / 2, k)
            if o < 1: f = f.copy(); f.putalpha(f.getchannel("A").point(lambda v: v * o))
            yield f
    return round(cx - size[0] / 2), round(cy - size[1] / 2), size, frames()


def make_layers(items, d, cfg):
    """One video per item. Returns what the final render needs to lay them on top."""
    out = d / "broll"; out.mkdir(exist_ok=True)

    def one(x):
        n = x["e"] - x["s"]
        if x["as"] == "full":
            px, py, size, frames = 0, 0, (cfg["width"], cfg["height"]), full_frames(x, n, cfg); p = out / f"{x['n']}.mp4"
            fmt = "rgb24"; enc = ["-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "10"]
        else:
            px, py, size, frames = over_frames(x, n, cfg); p = out / f"{x['n']}.mov"; fmt = "rgba"; enc = ["-c:v", "qtrle", "-pix_fmt", "argb"]
        q = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", fmt, "-s", f"{size[0]}x{size[1]}", "-r", str(cfg["fps"]), "-i", "-",
                              *enc, str(p)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if os.name == "nt": full_speed(q._handle)
        for f in frames: q.stdin.write(f.tobytes())
        q.stdin.close()
        if q.wait(): sys.exit(f"broll {x['n']}: could not be drawn.")
        return {"path": p, "x": px, "y": py, "s": x["s"], "e": x["e"], "alpha": x["as"] != "full"}
    with ThreadPoolExecutor(3) as ex: return list(ex.map(one, items))


def overlay_graph(layers, cfg, first):
    """FFmpeg steps from [base] to [mixed]; layer files are inputs number `first` and up."""
    g, last = "", "base"
    for i, l in enumerate(sorted(layers, key=lambda l: l["alpha"])):   # cards and icons above full-screen pictures
        l["input"] = first + i
        conv = "scale=in_range=pc:out_range=tv:out_color_matrix=bt709,format=yuva420p," if l["alpha"] else ""
        g += f"[{first + i}:v]{conv}setpts=(N+{l['s']})/({cfg['fps']}*TB)[b{i}];" \
             f"[{last}][b{i}]overlay={l['x']}:{l['y']}:eof_action=pass:enable='between(n,{l['s']},{l['e'] - 1})'[m{i}];"
        last = f"m{i}"
    return g, last, [l["path"] for l in sorted(layers, key=lambda l: l["input"])]
