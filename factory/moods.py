"""Mood table from the rulebook's sentiment pass: picture look, camera, voice speed, music colour, colour grade."""

MOODS = {
    #  name          picture look (added to every AI prompt)                         camera     voice  music (root Hz, brightness)  ffmpeg colour grade
    "eerie":       ("night, cold blue moonlight, mist, deep shadows, wary faces",          "creep",   1.01, (55.0, 0.15), "colorbalance=bs=0.10:bm=0.05,eq=brightness=-0.03:saturation=0.75"),
    "tense":       ("grey dawn light, one lonely figure, held breath, sharp shadows",      "steady",  1.04, (58.3, 0.25), "eq=contrast=1.08:saturation=0.8"),
    "naive hope":  ("bright summer sunlight, eager smiling faces, flags, open sky",        "lively",  1.12, (73.4, 0.60), "colorbalance=rs=0.06:rm=0.03,eq=saturation=1.05"),
    "misery":      ("grey rain, mud, exhausted hollow faces, heavy wet clothes",          "heavy",   1.04, (49.0, 0.15), "eq=saturation=0.6:brightness=-0.02"),
    "curious":     ("neutral even light, clear fine detail, calm composition",            "push",    1.10, (65.4, 0.45), "eq=saturation=0.95"),
    "wonder":      ("darkness lit by warm candlelight, amazed faces, soft glow",          "drift",   1.01, (61.7, 0.55), "colorbalance=rs=0.08:rm=0.04,eq=brightness=0.01"),
    "warm joy":    ("soft warm daylight, real smiles, warm tones",                       "relaxed", 1.11, (73.4, 0.65), "colorbalance=rs=0.07:gs=0.02,eq=saturation=1.05"),
    "grief":       ("flat grey light, bowed bare heads, quiet stillness",                "still",   0.99, (46.2, 0.10), "eq=saturation=0.55:brightness=-0.02"),
    "authority":   ("dim room, hard side light, stern faces, formal clothes",            "steady",  1.07, (51.9, 0.20), "eq=contrast=1.1:saturation=0.75"),
    "danger":      ("smoke and haze, distant fire glow, people ducking and running",     "shake",   1.06, (43.7, 0.35), "eq=contrast=1.12:saturation=0.8"),
    "bittersweet": ("misty golden light, quiet empty land, long shadows",                "drift",   1.01, (65.4, 0.40), "colorbalance=rs=0.05:bs=0.03,eq=saturation=0.85"),
}
NAMES = list(MOODS)


def look(m):
    return MOODS.get(m, MOODS["curious"])[0]


def camera(m):
    return MOODS.get(m, MOODS["curious"])[1]


def speed(m):
    return MOODS.get(m, MOODS["curious"])[2]


def music(m):
    return MOODS.get(m, MOODS["curious"])[3]


def grade(m):
    return MOODS.get(m, MOODS["curious"])[4]
