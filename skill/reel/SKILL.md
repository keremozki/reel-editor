---
name: reel
description: Edit a raw talking video into a finished vertical reel - cut pauses, stumbles and repeated lines, add captions, B-roll, level the voice. Use when the user types /reel, or gives a phone recording of themselves talking and wants it edited, cut or captioned, or gives feedback on a reel made this way.
---

# /reel VIDEO

The tool is in `REEL_EDITOR_FOLDER` (replace this with the folder you cloned it to). Run commands from that folder with `uv run -q python reel.py ...`.
It never changes the original video. You decide what to cut; the code does the exact cutting.

## Steps
1. Read `RULES.md` and follow every rule silently. Settings are in `settings.json`; the user's own go in `settings.local.json`.
2. `prep VIDEO --name dayNN`. Read all of the script it prints: every word has a number.
3. Edit `jobs/NAME/plan.json`:
   - `drop`: word ranges to remove, e.g. `[[28,31], 40]`. Remove false starts, repeated lines, stutters, filler "um/uh",
     and talk to the camera such as "let me do that again". Judge the hints yourself. Keep whole sentences that still make sense when joined.
   - `drop_time`: `[[start,end]]` in source seconds, for stumbles with no words.
   - `hold_pause`: `{"27": 0.6}` keeps 0.6s of the pause after word 27, for a punchline or dramatic beat.
   - `captions.fix`: `{"55": "artifacts."}` corrects one word; `""` hides a word already covered by its neighbour's fix.
     Also `break_after` (word numbers) and `hide` (ranges, e.g. where the video already has text).
   - `title`: `{"text": "Line one\nLine two", "end": 3.0}` opening text near the top; captions stay off until `end` (seconds in the
     finished video). Optional `y` (0-1, middle of the text). Look at frames across the whole title: it must clear the head.
   - `settings`: overrides for this video only, e.g. `{"speed": 1.1}` (whole video faster, voice keeps its pitch).
   Pauses of `min_pause` or longer go automatically. Check names and numbers in the captions against what was meant.
4. Plan the B-roll (section below), unless the user wants none.
5. Run `cuts NAME`. **Show the user the cut script and stop**: length before and after, what goes and why, any line you are unsure of, and the B-roll as a
   table (words, what appears, how). Settle every note under LOOK AT first. Wait for OK.
6. `render NAME`, then `check NAME`. Look at `sheet.jpg` for captions covering a face or existing text, and at `broll.jpg`
   (start, middle, end of each item) for wrong pictures, private things on screen and unreadable captions. Investigate every word mismatch:
   a word missing next to a cut may be clipped. Whisper mishearing the same sound differently is fine.
   For quick tries use `--preview` on both.
7. Give the path to `final.mp4`. You cannot hear it: say so, and ask the user to listen to the joins.

## B-roll
Run `library` (add the video's own folder as an argument if it holds other clips or pictures). It lists every file with a number.
If some have no description, look at the sheets it makes and fill in `about` in `library.json`, noting private or unsuitable parts.
Then fill `broll` in the plan. Each item is tied to words and its time follows the cuts:
- `{"words": [62,67], "file": 25, "from": 12.5}` full screen, voice continues. `file` is a library number or a full path. `from` = start in the clip.
- `"as": "card"` picture or screenshot over the talking picture. `"as": "left"` / `"right"` icon beside the head.
- `{"words": [39,46], "stat": 159, "of": 221, "label": "problems left"}` number that counts up; `of` adds a bar. Optional `before`, `after`, `decimals`.
- `{"words": [39,61], "grid": 159, "keep": 3, "fade": 47, "pick": 58, "labels": ["159 problems left", "Most of them can wait", "Only 3 are high priority"]}`
  one square per thing; most go dark at word `fade`, the few that matter light up at word `pick`. For "most of these do not matter".
- Optional: `hold` (extra seconds), `speed`, `focus` [x,y] 0-1 for cropping, `fit` fill/whole, `zoom` in/out/none, `size`, `y`.
Choosing:
- Only where it shows what is being said at that moment. A loose match is worse than the face. No item is fine.
- Roughly one every 4-6 s of face, 1.5-3 s each. Face stays for the opening, jokes, opinions and the last line.
- Leave parts alone where the video already shows something (a laptop screen, an object).
- Icons on the exact app name. Numbers only if said, shown or looked up in the user's own data; never invent one.
- Order: the user's own media, then a screenshot. A drawn card (`grid`, `stat`) when it explains the point; if none fits, build a new one in `broll.py`. Not other creators' videos. PERSONAL files only when asked.
- If a good moment has no fitting file, tell the user in one line what to film or screenshot.

## Feedback
Fix this video first, then decide where a lasting preference belongs:
- a number (pause length, caption size, loudness) -> `settings.local.json`
- a new name Whisper mishears -> `names` in `settings.local.json`
- a judgement -> `RULES.md`, following its upkeep notes, then run `rules`
- only about this video -> its `plan.json`
Tell the user in one line what was saved.

If transcription is weak, try `prep ... --model medium --force` (slower; `--force` resets the plan).
