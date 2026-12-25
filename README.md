# reel-editor

Turns a raw video of you talking into a finished vertical reel, on your own computer.

- cuts pauses, false starts and repeated lines
- adds short captions and an optional opening title
- shows B-roll on the exact words you say: clips, photos, screen recordings, icons and small animated cards
- evens out your voice and sets the loudness for social media
- listens to the result again and compares it with the plan

It is made to be used with [Claude Code](https://claude.com/claude-code): Claude reads the transcript and decides what to cut
and show, you approve it, and the code does the exact editing. You can also write the plan by hand.
Your video is processed locally; with Claude Code, the transcript and some still frames are read by Claude.

## Install

You need [uv](https://docs.astral.sh/uv/) and a recent full build of [FFmpeg](https://ffmpeg.org/) (version 8, with libass and zscale) on your PATH.

```
git clone https://github.com/keremozki/reel-editor
cd reel-editor
uv run python -m unittest discover -s tests
```

The speech model (about 500 MB) downloads the first time you use it. English only by default.

**Tested on Windows 11 only.** It should run on macOS and Linux, but set `caption_font` to a font you have.

For the `/reel` command in Claude Code, copy `skill/reel` to `~/.claude/skills/reel` and put your folder in the marked place in `SKILL.md`.
Then type `/reel path/to/video.mp4`.

## Use it by hand

```
uv run python reel.py prep video.mp4 --name day1    # transcribe, every word gets a number
                                                    # edit jobs/day1/plan.json
uv run python reel.py cuts day1                     # see what stays and goes
uv run python reel.py render day1                   # jobs/day1/final.mp4
uv run python reel.py check day1                    # compare the result with the plan
```

A plan looks like this (all parts are optional; [SKILL.md](skill/reel/SKILL.md) explains every option):

```json
{
  "drop": [[28, 31], 40],
  "title": {"text": "Building an app\nDay 1", "end": 3.0},
  "captions": {"fix": {"55": "artifacts."}},
  "broll": [
    {"words": [62, 67], "file": "clips/desk.mp4", "from": 12.5},
    {"words": [39, 61], "grid": 159, "keep": 3, "fade": 47, "pick": 58,
     "labels": ["159 problems left", "Most of them can wait", "Only 3 are high priority"]}
  ],
  "settings": {"speed": 1.1}
}
```

## Your own settings

Put changes in `settings.local.json`; it overrides `settings.json` and is never committed.

```json
{
  "names": ["Words the transcript", "gets wrong"],
  "library": ["~/Videos/B-roll"]
}
```

`reel.py library` lists the B-roll in those folders. Your taste rules go in `RULES.md` (copied from `RULES.example.md` the first time you run `reel.py rules`).
Videos, transcripts, the library list and your rules are all in `.gitignore`.

## Known limits

- Whisper sometimes mishears names. Add them to `names` or fix them in the plan.
- iPhone HDR video is converted to normal colours, but this was only tested on a made-up clip.
- Nobody can check how a cut sounds except you: listen before posting.

## License

MIT. The font in `fonts/` is a fixed-weight copy of [Sofia Sans Extra Condensed](https://github.com/lettersoup/Sofia-Sans), renamed, under the SIL Open Font License (`fonts/OFL.txt`).
