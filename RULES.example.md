# Taste rules

Binding: apply silently, never ask the owner to confirm one again.

Upkeep (`reel.py rules` checks the limits):
- At most 30 rules, 200 characters each. At the cap, retire one before adding.
- A note that refines an existing rule edits that line and raises its count. Never add a second line on the same ground.
- A note that is really a number goes in `settings.json`, not here. A rule enforced by code is deleted from here.
- No notes about one video only; those belong in that job's plan.
- Count 3 or more means the rule keeps being missed: turn it into code.

Format: `- [area] xCOUNT rule`, area = cut, captions, broll, sound, general.

## Rules
- [cut] x1 Never drop a word only because it is informal. Cut mistakes, not personality.
- [cut] x1 When a line is said twice, keep the last complete version unless an earlier one is clearly better.
- [broll] x1 B-roll must add meaning: show the point being made, not just repeat a number or word already said.
