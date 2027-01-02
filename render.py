"""What the video shows: the status title and the 1280x720 thumbnail."""

from __future__ import annotations

import math
import os
import re

import numpy as np

import commands
import life
from universe import ALIVE, CONTESTED, DIED, FLATLINING, GEN_SECONDS, Universe

TITLE_BASE = "This video dies when its universe gets stuck in a loop"
CELL = 10  # px per cell: 128x72 cells -> 1280x720
THUMB_W, THUMB_H = 1280, 720  # YouTube's recommended thumbnail size; bigger boards are scaled to fit

BG = (10, 12, 16)
GRID = (22, 25, 32)
HIGHLIGHT = (255, 255, 255)  # cells injected since the last render
# Paint a move can ask for (commands.COLORS, in that order: paint 1..7). Unpainted
# cells take the phase color (green while it's alive).
PAINT = {"red": (242, 72, 72), "orange": (255, 150, 50), "yellow": (250, 225, 60), "blue": (70, 140, 255),
         "purple": (170, 105, 255), "pink": (255, 110, 200), "cyan": (60, 220, 235)}
PHASE_COLOR = {
    ALIVE: (120, 230, 160),
    FLATLINING: (240, 90, 90),
    CONTESTED: (250, 200, 80),
    DIED: (120, 122, 135),
}


def time_left(gens: int, gen_seconds: int = GEN_SECONDS) -> str:
    """Short form for the thumbnail: '14h left', '45m left'."""
    secs = gens * gen_seconds
    if secs >= 3600:
        return f"{math.ceil(secs / 3600)}h left"
    return f"{max(1, math.ceil(secs / 60))}m left"


def duration(secs: float) -> str:
    """Countdown clock for titles, rounded down to the quarter hour (the title
    changes at most every 15 minutes): '3d 13h 45m', '14h 30m', '45m', 'under 15m'."""
    q = max(0, int(secs)) // 900 * 900
    d, h, m = q // 86400, q % 86400 // 3600, q % 3600 // 60
    if d:
        return f"{d}d {h:02d}h {m:02d}m"
    if h:
        return f"{h}h {m:02d}m"
    return f"{m}m" if m else "under 15m"


VERB = "dies"  # one place to change the title's verb (e.g. "self-destructs")


def title(u: Universe, gen_seconds: int = GEN_SECONDS, stuck_gen: int | None = None,
          horizon_gens: int | None = None, saves: int = 0) -> str:
    """The video title: a countdown to death, plus " · saved N×" once comments
    have saved it from a countdown (last, so a phone cutting it off loses nothing).

    ALIVE needs the forecast (`stuck_gen`: when it would get stuck if nobody
    comments; None with `horizon_gens` = not within that many generations)."""
    base = _title(u, gen_seconds, stuck_gen, horizon_gens)
    base = f"{base} · saved {saves}×" if saves else base
    # the video is weeks old but its title is the live countdown: say so (a viewer asked "1 month ago?", Dec 9)
    return base + LIVE_TAG if len(base + LIVE_TAG) <= 100 else base


LIVE_TAG = " · live title"  # last, so a phone cutting the title off loses nothing


def _title(u: Universe, gen_seconds: int, stuck_gen: int | None, horizon_gens: int | None) -> str:
    if u.phase == DIED:
        return f"This video died: its universe got stuck in a loop"
    if u.phase == FLATLINING:
        return f"This video {VERB} in {duration(u.gens_left() * gen_seconds)}: its universe is stuck in a loop"
    if u.phase == CONTESTED:
        if stuck_gen is not None:  # how long it lasts now if nobody else comments
            when = duration((stuck_gen + u.flatline_gens - u.generation) * gen_seconds)
            return f"This video dies in {when} if nobody comments: a comment broke the loop"
        return f"This video might die in {duration(u.gens_left() * gen_seconds)}: a comment broke the loop"
    if stuck_gen is not None:
        when = duration((stuck_gen + u.flatline_gens - u.generation) * gen_seconds)
    elif horizon_gens is not None:
        when = f"{(horizon_gens + u.flatline_gens) * gen_seconds // 86400}+ days"  # beyond the forecast
    else:
        return f"{TITLE_BASE}"
    return f"This Game of Life video {VERB} in {when} if nobody comments"


_BRAILLE_BITS = ((0, 0, 0x01), (0, 1, 0x02), (0, 2, 0x04), (1, 0, 0x08),
                 (1, 1, 0x10), (1, 2, 0x20), (0, 3, 0x40), (1, 3, 0x80))


def braille(grid: np.ndarray) -> str:
    """The grid as Unicode braille, 2x4 cells per character (128x72 -> 64x18).

    About 3.5 KB of UTF-8, small enough for a video description (5000 bytes)."""
    h, w = grid.shape
    ph, pw = -h % 4, -w % 2
    g = np.pad(grid, ((0, ph), (0, pw)))
    code = np.zeros((g.shape[0] // 4, g.shape[1] // 2), dtype=np.int32)
    for dx, dy, bit in _BRAILLE_BITS:
        code += g[dy::4, dx::2].astype(np.int32) * bit
    return "\n".join("".join(chr(0x2800 + c) for c in row) for row in code)


def _font(size: int):
    from PIL import ImageFont

    return ImageFont.load_default(size=size)


def big_left(secs: float) -> str:
    """Thumbnail countdown, rounded down: '9 DAYS', '1 DAY' (24-48 h), '14 HOURS', '45 MINUTES'.
    Hours only in the last day, so hourly thumbnail refreshes happen only in the crisis."""
    secs = max(0, int(secs))
    if secs >= 2 * 86400:
        return f"{secs // 86400} DAYS"
    if secs >= 86400:
        return "1 DAY"
    if secs >= 2 * 3600:
        return f"{secs // 3600} HOURS"
    if secs >= 3600:
        return "1 HOUR"
    m = max(1, secs // 60)
    return f"{m} MINUTE" + ("" if m == 1 else "S")


THUMB_TZ = "America/New_York"


def _at(launch_time: float, gen: int, gen_seconds: int, fmt: str) -> str:
    import datetime as dt
    from zoneinfo import ZoneInfo
    t = dt.datetime.fromtimestamp(launch_time + gen * gen_seconds, ZoneInfo(THUMB_TZ))
    return t.strftime(fmt).replace(" 0", " ")


def clock(now: float, date: bool = True) -> str:
    """When something was last updated: 'Mon Nov 9, 3:15 PM ET' ('Mon 3:15 PM ET' without the date)."""
    return _at(now, 0, 0, "%a %b %d, %I:%M %p ET" if date else "%a %I:%M %p ET")


def headline(u: Universe, gen_seconds: int = GEN_SECONDS, stuck_gen: int | None = None,
             horizon_gens: int | None = None, launch_time: float | None = None) -> tuple[str, str]:
    """(big line, small line) for the thumbnail. Dates, not countdowns: a date
    stays true while time passes, so a thumbnail that can only be re-uploaded a
    few times a day goes out of date only when a comment really changes things.
    (Without `launch_time`, falls back to the countdown wording.)"""
    if launch_time is None:
        return _headline_countdown(u, gen_seconds, stuck_gen, horizon_gens)
    day = lambda g: _at(launch_time, g, gen_seconds, "%a %b %d").upper()  # noqa: E731  'MON NOV 10'
    when = lambda g: _at(launch_time, g, gen_seconds, "%a %I:%M %p ET")  # noqa: E731  'Tue 9:50 PM ET'
    if u.phase == DIED:
        return "DIED", f"stuck in a loop · died {_at(launch_time, u.died_gen, gen_seconds, '%b %d')}, gen {u.died_gen:,}"
    if u.phase == FLATLINING:
        return "STUCK IN A LOOP", f"dies {when(u.deadline_gen)} unless a comment breaks it"
    if u.phase == CONTESTED:
        if stuck_gen is not None:
            on = _at(launch_time, stuck_gen + u.flatline_gens, gen_seconds, "%a %b %d, %I:%M %p ET")  # can be days off
            return "A COMMENT BROKE THE LOOP", f"if nobody comments, it dies {on}"
        return "A COMMENT BROKE THE LOOP", f"it lives if still changing {when(u.deadline_gen)}"
    if stuck_gen is not None:
        return f"DIES {day(stuck_gen + u.flatline_gens)}", f"if nobody comments · gen {u.generation:,}"
    if horizon_gens is not None:
        return f"LIVES PAST {day(u.generation + horizon_gens + u.flatline_gens)}", "even if nobody comments"
    return "ALIVE", f"gen {u.generation:,}"


def _headline_countdown(u: Universe, gen_seconds: int, stuck_gen: int | None,
                        horizon_gens: int | None) -> tuple[str, str]:
    if u.phase == DIED:
        return "DIED", f"its universe got stuck in a loop · gen {u.died_gen:,}"
    if u.phase in (FLATLINING, CONTESTED):
        left = big_left(u.gens_left() * gen_seconds)
        if u.phase == FLATLINING:
            return f"DIES IN {left}", f"stuck in a loop · gen {u.generation:,}"
        if stuck_gen is not None:
            left = big_left((stuck_gen + u.flatline_gens - u.generation) * gen_seconds)
            return f"DIES IN {left}", f"a comment broke the loop · if nobody comments · gen {u.generation:,}"
        return f"MIGHT DIE IN {left}", f"a comment broke the loop · gen {u.generation:,}"
    if stuck_gen is not None:
        big = "DIES IN " + big_left((stuck_gen + u.flatline_gens - u.generation) * gen_seconds)
    elif horizon_gens is not None:
        big = f"DIES IN {(horizon_gens + u.flatline_gens) * gen_seconds // 86400}+ DAYS"
    else:
        big = "ALIVE"
    return big, f"if nobody comments · gen {u.generation:,}"


def thumbnail(u: Universe, path: str, highlight=(), gen_seconds: int = GEN_SECONDS,
              stuck_gen: int | None = None, horizon_gens: int | None = None,
              launch_time: float | None = None) -> int:
    """Write the thumbnail PNG. `highlight` is an iterable of (x, y) cells to
    emphasize if alive (cells injected since the last render). The text is the
    countdown from headline(). Returns bytes."""
    from PIL import Image, ImageDraw

    h, w = u.grid.shape
    color = np.array(PHASE_COLOR[u.phase], np.uint8)
    hl = life.mask(highlight, (h, w)) if highlight else np.zeros((h, w), np.uint8)

    cell = max(4, min(CELL, THUMB_W // w))  # 10 px for 128x72; bigger boards get smaller cells
    inner = np.zeros((cell, cell), bool)
    inner[1:-1, 1:-1] = True
    tile = np.tile(inner, (h, w))
    alive = np.kron(u.grid, np.ones((cell, cell), np.uint8)).astype(bool) & tile
    lit = np.kron(u.grid & hl, np.ones((cell, cell), np.uint8)).astype(bool) & tile

    img = np.empty((h * cell, w * cell, 3), np.uint8)
    img[:] = GRID
    img[tile] = BG
    img[alive] = color
    img[lit] = HIGHLIGHT

    im = Image.fromarray(img)
    if im.size != (THUMB_W, THUMB_H):
        im = im.resize((THUMB_W, THUMB_H), Image.LANCZOS)
    im = im.convert("RGBA")
    band = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(band)
    W, H = im.size
    # Everything sits bottom-LEFT: YouTube overlays the video length on the
    # bottom-right corner (and hover icons on the top-right).
    for i in range(70):  # soft fade into the band
        d.line([(0, H - 210 - i), (W, H - 210 - i)], fill=(0, 0, 0, int(200 * (1 - i / 70))))
    d.rectangle([0, H - 210, W, H], fill=(0, 0, 0, 200))
    big, small = headline(u, gen_seconds, stuck_gen, horizon_gens, launch_time)
    size = 110
    while size > 60 and d.textlength(big, font=_font(size)) > W * 0.76:  # stay clear of the duration badge
        size -= 4
    small_size = 50
    while small_size > 30 and d.textlength(small, font=_font(small_size)) > W * 0.76:
        small_size -= 2
    # Reads top to bottom: "DIES IN 9 DAYS" / "if nobody comments · gen 385"
    d.text((36, H - 92), big, font=_font(size), fill=PHASE_COLOR[u.phase] + (255,), anchor="ls")
    d.text((40, H - 34), small, font=_font(small_size), fill=(235, 235, 240, 255), anchor="ls")
    # top-left (YouTube's hover icons sit top-right): the title and this picture follow the live universe
    tag = "LIVE TITLE · it updates itself"
    tw = d.textlength(tag, font=_font(34))
    d.rounded_rectangle([28, 26, 28 + tw + 40, 26 + 58], radius=14, fill=(0, 0, 0, 170))
    d.ellipse([44, 46, 62, 64], fill=(235, 72, 72, 255))
    d.text((72, 55), tag, font=_font(34), fill=(240, 240, 245, 255), anchor="lm")
    im = Image.alpha_composite(im, band).convert("RGB")

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    im.save(path, "PNG", optimize=True)
    size = os.path.getsize(path)
    if size >= 2 * 1024 * 1024:
        raise RuntimeError(f"thumbnail {path} is {size} bytes; must be under 2 MB")
    return size


# ---------------------------------------------------------------- pinned comment
COMMENT_MAX = 10_000  # characters in a YouTube comment; the status comments stay well under it
PINNED_MARKERS = ("Latest changes to the universe", "This video is alive", "This Short is alive",
                  "This Short is a replay", "The video is the explainer")  # the owner's status comment
LIVE_ADDRESS = "davidackerman.github.io/still-life"
STREAM_URL = "https://www.youtube.com/channel/UCh9o5dGhiczNcq29QsRZ6pg/live"  # whatever the channel has live now
PHASE_WORDS = {
    "cycle_detected": "got stuck in a loop: the 24-hour countdown started",
    "new_cycle": "fell into a new loop: the countdown restarted",
    "reentered_cycle": "fell back into its loop: the countdown kept running",
    "injection": "a comment broke the loop",
    "survived_deadline": "saved: still changing when the countdown ran out",
    "deadline": "died",
}
# The status comments' first line: many viewers don't know that a comment does anything here, or what
HOOK = ("Your comment does something here: it drops dots into a tiny world that's running live. "
        "They can keep it going longer or end it sooner. Type anything!")


def coarse_left(secs: float) -> str:
    """Pinned-comment countdown, coarse so the comment isn't edited constantly:
    '~4 days', '~1 day', then hours only in the last day."""
    secs = max(0, int(secs))
    if secs >= 2 * 86400:
        return f"~{secs // 86400} days"  # rounded down, like the title and thumbnail
    if secs >= 86400:
        return "~1 day"
    if secs >= 2 * 3600:
        return f"~{secs // 3600} hours"
    return "under 2 hours"


def move_text(e: dict) -> str:
    """A logged move as you'd type it: 'glider 10,20 se', 'glider 10,20 se blue',
    'glider 10,20 se black' (an eraser)."""
    if e.get("erase"):
        return f"{e['command']} {commands.ERASE}"
    return e["command"] + (f" {e['color']}" if e.get("color") else "")


def move_label(e: dict) -> str:
    """A move's label where it lands: as typed, and an eraser says what it erased."""
    if e.get("erase") and "killed" in e:
        return move_text(e) + (f" · erased {e['killed']} cell{'s' * (e['killed'] != 1)}" if e["killed"] else " · erased nothing")
    return move_text(e)


def event_line(ev: dict) -> str | None:
    """One line of the pinned comment for a logged event (game data only)."""
    if ev["type"] == "injection":
        return f"gen {ev['gen']:,}: {move_text(ev)}" + ("" if ev["changed"] else " (changed nothing)")
    if ev["type"] == "phase":
        return f"gen {ev['gen']:,}: {PHASE_WORDS.get(ev['reason'], ev['to'].lower())}"
    return None


def short_span(secs: float) -> str:
    """'3d 5h', '14h', '2h 05m', '45m'."""
    secs = max(0, int(secs))
    d, rem = divmod(secs, 86400)
    h, m = rem // 3600, rem % 3600 // 60
    if d:
        return f"{d}d {h}h"
    if h >= 3:
        return f"{h}h"
    return f"{h}h {m:02d}m" if h else f"{m}m"


def life_left(stuck: int | None, gen: int, flatline: int, gen_seconds: int, horizon: int) -> str:
    """How long a universe at `gen` has left if nobody comments: '8d 21h', '14h'."""
    if stuck is None:
        return f"{(horizon + flatline) * gen_seconds // 86400}d+"
    return short_span((stuck + flatline - gen) * gen_seconds)


def effect_suffix(effect: dict, flatline: int, gen_seconds: int) -> str:
    """' · 8 days → 2 days': the time it had left before and after this comment."""
    h = effect.get("horizon", 30000)
    b = life_left(effect["before"], effect["gen"], flatline, gen_seconds, h)
    a = life_left(effect["after"], effect["gen"], flatline, gen_seconds, h)
    return f" · {b} → {a}" if a != b else f" · still {a}"


def effect_gain(eff: dict) -> int:
    """Generations of life one move gave (+) or took (-), if nobody else commented
    (engine.effect_gens). No loop within the forecast counts as one at its horizon."""
    def end(stuck):
        return stuck if stuck is not None else eff["gen"] + eff.get("horizon", 30000)
    return end(eff["after"]) - end(eff["before"])


def signed_span(gens: int, gen_seconds: int) -> str:
    """'+1d 6h', '−3h', '+2d' (as the leaderboard writes them)."""
    span = short_span(abs(gens) * gen_seconds)
    return ("+" if gens > 0 else "−") + (span[:-3] if span.endswith(" 0h") else span)


def effect_words(eff: dict | None, changed: bool, flatline: int, gen_seconds: int, long: bool = False) -> str:
    """What one move did to the time it has left if nobody else comments: '+1d 6h', '−3h',
    'no change to its time'; `long` adds before → after: '+1d 6h (3d 21h → 5d 3h left)'.
    A side beyond the forecast ('41d+') has no exact difference, so then only before → after."""
    if not changed:
        return "didn't change the board"
    if eff is None:
        return "changed the board"
    h = eff.get("horizon", 30000)
    b = life_left(eff["before"], eff["gen"], flatline, gen_seconds, h)
    a = life_left(eff["after"], eff["gen"], flatline, gen_seconds, h)
    gain = effect_gain(eff)
    if a == b or gain == 0:
        return f"no change to its time ({a} left)" if long else "no change to its time"
    if eff["after"] is None or eff["before"] is None:
        return f"{b} → {a} left"
    return f"{signed_span(gain, gen_seconds)} ({b} → {a} left)" if long else signed_span(gain, gen_seconds)


def when_at(launch_time: float, gen: int, gen_seconds: int, now_gen: int) -> str:
    """'Wed 9:40 PM ET', with the date when it is more than 6 days from `now_gen`: 'Wed Dec 16, 9:40 PM ET'."""
    far = abs(gen - now_gen) * gen_seconds > 6 * 86400
    return _at(launch_time, gen, gen_seconds, "%a %b %d, %I:%M %p ET" if far else "%a %I:%M %p ET")


def fate_line(u: Universe, forecast: dict | None, launch_time: float, gen_seconds: int = GEN_SECONDS,
              horizon: int = 30000, short: bool = False) -> str:
    """Where it stands now if nobody else comments, as a sentence ("If nobody else comments, it now dies
    Wed 9:40 PM ET."), or `short` for the live chat ("Dies Wed 9:40 PM ET if nobody else plays.")."""
    g, f = u.generation, forecast or {}
    when = lambda gen: when_at(launch_time, gen, gen_seconds, g)  # noqa: E731
    if u.phase == DIED:
        return "It died." if short else "The universe has died."
    if u.phase == FLATLINING:
        return (f"STUCK in a loop: dies {when(u.deadline_gen)} unless someone plays." if short else
                f"It's stuck in a loop: it dies {when(u.deadline_gen)} unless someone breaks it.")
    if u.phase == CONTESTED:
        if f.get("death_gen") is not None:
            return (f"Loop broken for now: dies {when(f['death_gen'])} if nobody else plays." if short else
                    f"The loop is broken for now. If nobody else comments, it dies {when(f['death_gen'])}.")
        return (f"Loop broken for now: it lives if still changing {when(u.deadline_gen)}." if short else
                f"The loop is broken for now: it lives if it's still changing {when(u.deadline_gen)}.")
    if f.get("stuck_gen") is None:
        days = (horizon + u.flatline_gens) * gen_seconds // 86400
        return (f"No loop in sight for {days}+ days." if short else
                f"If nobody else comments, it won't get stuck for at least {days} days.")
    end = when(f["stuck_gen"] + u.flatline_gens)
    return f"Dies {end} if nobody else plays." if short else f"If nobody else comments, it now dies {end}."


REPLY_MARK = "Bot:"  # every reply and chat summary starts with it; the bot never reads its own replies as moves
REPLY_MARKS = (REPLY_MARK, "🤖")  # (the robot until Jan 1, 2027: its older replies are still up)
# How a reply to a returning player ends, picked by the comment (so they don't all read the same: spam filters)
REPLY_AGAIN = ("Comment again to try to save it.", "Got another move? Comment it.", "Comment again and see what happens.")
# Said when the move was one the bot itself suggested and it cost time (replies.note's rec["suggested"])
REPLY_SORRY = {"board": "I suggested that one, but the board changed before yours landed. Sorry!",
               "timing": "I suggested that one, but the timing didn't work out. Sorry!"}


def reply_links(gen: int) -> str:
    """Where to see a move: the 24/7 live stream, and the live page opened at the move's own generation
    (docs/index.html reads ?gen=N), so its author can replay the moment it landed, and test a next move
    in its move lab (which always tests on the board as it is now)."""
    return f"Watch it live: {STREAM_URL} · Replay your move, or test your next one: {LIVE_ADDRESS}/?gen={gen}"


def reply_text(rec: dict, u: Universe, forecast: dict | None, launch_time: float, gen_seconds: int = GEN_SECONDS,
               horizon: int = 30000, variant: int = 0) -> str:
    """The reply under a returning player's comment whose move landed (`rec`: replies.note's record), in plain words
    (Jan 1: "WHAT", answered a viewer to "−1d 1h (3d 6h → 2d 4h left)"): what it did, an apology if the bot had
    suggested it and it cost time, and when the world dies now. Never the comment's own words. It ends with where
    to see it: the live stream, and a replay of the moment it landed."""
    sorry = REPLY_SORRY.get(rec.get("suggested")) if rec["changed"] and rec.get("eff") and effect_gain(rec["eff"]) < 0 else None
    now, again = _fate_now(u, forecast or {}, launch_time, gen_seconds, horizon, REPLY_AGAIN[variant % len(REPLY_AGAIN)])
    body = " ".join(t for t in (REPLY_MARK, _did(rec, gen_seconds), sorry, now, again) if t)
    return f"{body}\n{reply_links(rec['gen'])}"


def long_span(secs: float) -> str:
    """'1 day 3 hours', '14 hours', '45 minutes': a span in whole words, for someone new to the game."""
    n = lambda k, word: f"{k} {word}{'s' * (k != 1)}"  # noqa: E731
    d, rem = divmod(max(0, int(secs)), 86400)
    h, m = rem // 3600, rem % 3600 // 60
    if d:
        return n(d, "day") + (f" {n(h, 'hour')}" if h else "")
    return n(h, "hour") if h else n(m, "minute")


def _shape(rec: dict) -> str | None:
    """The pattern a move named ("glider"), or None (a random patch: the comment named none)."""
    shape = rec["command"].split(" ", 1)[0]
    return shape if shape in ("glider", *commands.SHAPES) or shape in life.PATTERNS else None


def _a(words: str) -> str:
    """'a glider', 'an acorn'."""
    return f"{'an' if words[0] in 'aeiou' else 'a'} {words}"


def _verdict(rec: dict, gen_seconds: int) -> str | None:
    """What a move did to the time left: 'set off a chain reaction that keeps the world going 14 hours longer.',
    '... that ends the world 1 day 1 hour sooner.', '' (no change), or None when that isn't known."""
    eff = rec.get("eff")
    gain = effect_gain(eff) if eff else 0
    known = eff and eff["before"] is not None and eff["after"] is not None  # else there is no exact difference
    span = long_span(abs(gain) * gen_seconds) if known else "a lot"
    if gain > 0:
        return f"set off a chain reaction that keeps the world going {span} longer."
    if gain < 0:
        return f"set off a chain reaction that ends the world {span} sooner."
    return "" if known else None


def _did(rec: dict, gen_seconds: int) -> str:
    """What a returning player's move did: 'Your comment dropped a glider into the live world. That set off a chain
    reaction that ends the world 1 day 1 hour sooner.'. "Dots": what cells look like, whatever the stream's look."""
    if not rec["changed"]:
        return ("Your comment landed in the live world, but " +
                ("there were no dots there to erase." if rec.get("erase") else "it didn't change anything this time."))
    shape, k, tint = _shape(rec), rec.get("killed", 0), f"{color} " if (color := _paint(rec)) else ""
    what = (f"erased {k} dot{'s' * (k != 1)} in" if rec.get("erase") else
            f"dropped {_a(tint + shape) if shape else f'a few {tint}dots'} into")
    verdict = _verdict(rec, gen_seconds)
    return f"Your comment {what} the live world" + (
        f". That {verdict}" if verdict else "." if verdict is None else ", but that didn't change how long it will last.")


def _fate_now(u: Universe, f: dict, launch_time: float, gen_seconds: int, horizon: int, again: str) -> tuple[str, str]:
    """(where the world stands now, what to do next), for a reply; `again` is the usual next step."""
    when = lambda gen: when_at(launch_time, gen, gen_seconds, u.generation)  # noqa: E731
    if u.phase == DIED:
        return "The world has died since.", ""
    if u.phase == FLATLINING:
        return f"It's stuck repeating itself now, and dies {when(u.deadline_gen)} unless a comment breaks the loop.", again
    if u.phase == CONTESTED and f.get("death_gen") is None:
        return (f"It was stuck repeating itself, but it's free for now: it lives if it's still changing {when(u.deadline_gen)}.",
                "Comment again to try to help it.")
    if u.phase != CONTESTED and f.get("stuck_gen") is None:
        days = (horizon + u.flatline_gens) * gen_seconds // 86400
        return f"If nobody else comments, it lives at least {days} more days.", "Comment again to change that."
    end = f["death_gen"] if u.phase == CONTESTED else f["stuck_gen"] + u.flatline_gens
    return f"It now dies {when(end)} unless another comment changes that.", again


def first_reply(rec: dict, u: Universe, forecast: dict | None, launch_time: float,
                gen_seconds: int = GEN_SECONDS, horizon: int = 30000) -> str:
    """The reply to someone's very first move (Dec 22: "What", answered a viewer to the detailed one). They may not
    know there is a game, so it says what this is, what their comment did and what to do next: no coordinates,
    no before → after, no links. Like reply_text, never the comment's own words."""
    if not rec["changed"]:
        did = "Your comment landed in a tiny world that's running live on this channel, but it didn't change anything this time."
    else:
        shape, k = _shape(rec), rec.get("killed", 0)
        what = (f"erased {k} dot{'s' * (k != 1)} in" if rec.get("erase") else
                f"dropped {_a(shape) + ' (a pattern of dots)' if shape else 'a few dots'} into")
        it, verdict = "that" if rec.get("erase") else "yours", _verdict(rec, gen_seconds)
        did = (f"Your comment just {what} a tiny world that's running live on this channel. "
               "Dots spread, move or die depending on the dots around them" +
               (f", and {it} {verdict}" if verdict else "." if verdict is None else
                f", but this time {it} didn't change how long the world will last."))
    now, again = _fate_now(u, forecast or {}, launch_time, gen_seconds, horizon, "Comment again to drop more dots.")
    watch = "Tap our name to watch it live." if again else ""  # (links in a Short's comments can't be tapped)
    return " ".join(t for t in (REPLY_MARK, did, now, watch, again) if t)


def ask_reply(fate: str, paste: str | None) -> str:
    """The answer under a comment that asked what to play ("help", commands.asks): the move just tested to give it
    the most time (savemove.line), or, when nothing tried was sure to, that any move is a gamble. Then where to
    test one first."""
    if paste:
        return f"{REPLY_MARK} {fate} {paste}: {LIVE_ADDRESS}".replace("  ", " ")
    return (f"{REPLY_MARK} {fate} Nothing I tried just now is sure to give it more time, so any move is a gamble: "
            f"say anything, or test a move first on the live page: {LIVE_ADDRESS}").replace("  ", " ")


def _paint(rec: dict) -> str | None:
    """A move's paint: the record's color, or the color word its move ends with, as render.move_text writes it."""
    return rec.get("color") or next((c for c in commands.COLORS if rec.get("move", "").endswith(" " + c)), None)


def patch_words(rec: dict) -> str:
    """A random patch as the replies tell it: 'random patch at 45,35', 'blue random patch at 45,35'
    (its paint: _paint)."""
    where = rec["command"].rsplit(" ", 1)[-1]
    color = _paint(rec)
    return f"{color + ' ' if color else ''}random patch at {where}"


_HANDLE_RE = re.compile(r"[\w.\-]{3,30}")  # a YouTube handle: 3-30 letters, digits, _ - . (any script)


def chat_handle(display_name: str | None) -> str | None:
    """'@handle' to address a chat player by, from the live chat's authorDetails.displayName, which is the
    @handle for most players now. Only a plausible handle: anything else (an old-style display name with
    spaces, odd characters, or anything that could read as a web address) gives None, and the move is
    told without a name. Used in memory only: never stored, never logged."""
    name = (display_name or "").strip()
    if not name.startswith("@"):
        return None
    h = name[1:]
    if (not _HANDLE_RE.fullmatch(h) or h[0] in ".-" or h[-1] in ".-" or ".." in h
            or re.search(r"\.[^\W\d_]{2,}", h) or h.lower().startswith("www")):  # "@name.com", "@www..."
        return None
    return "@" + h


def chat_item(r: dict, flatline: int, gen_seconds: int, addressed: bool, compact: bool = False) -> str:
    """One chat move as the summary tells it: 'your message became a random patch at 90,12: +10h',
    'acorn 127,37 red landed: +3h'; `compact` (when a run's moves don't fit one message otherwise):
    'random patch at 90,12: +10h', 'acorn 127,37 red: +3h'. Never the message's own words."""
    if compact:
        what = patch_words(r) if r["command"].startswith("random") else r["move"]
        return f"{what}: {effect_words(r.get('eff'), r['changed'], flatline, gen_seconds)}"
    if r["command"].startswith("random"):
        whose = f"your message became a {patch_words(r)}" if addressed else patch_words(r)  # (not addressed: not "your")
        if not r["changed"]:
            return f"{whose}, but didn't change the board"
        return f"{whose}: {effect_words(r.get('eff'), True, flatline, gen_seconds)}"
    if not r["changed"]:
        return f"{r['move']} landed but didn't change the board"
    return f"{r['move']} landed: {effect_words(r.get('eff'), True, flatline, gen_seconds)}"


def chat_summaries(recs: list[dict], fate: str, flatline: int, gen_seconds: int, limit: int = 200,
                   most: int = 2) -> list[str]:
    """The live chat's messages for this run's chat moves, each mover addressed by @handle (`r["who"]`,
    in memory only; None: told without a name): 'Bot: @AwflWaffl your message became a random patch at
    90,12: +10h · @Robloxdudeidfk acorn 127,37 red landed: +3h. Dies Mon 2:12 AM ET if nobody else plays.'
    One person's moves go together ('; '). Each message within `limit` characters (YouTube's 200): when it
    doesn't fit, the shorter wording (chat_item's compact), then up to `most` messages, the last ending with
    where it stands now; past that, 'and N more'."""
    order: dict = {}
    for i, r in enumerate(recs):
        order.setdefault(r.get("author", i), len(order))
    units = sorted(((order[r.get("author", i)], i, r) for i, r in enumerate(recs)), key=lambda t: t[:2])

    def text(part, tail, compact=True):
        segs, prev = [], None
        for a, _, r in part:
            item = chat_item(r, flatline, gen_seconds, bool(r.get("who")), compact)
            if segs and a == prev:
                segs[-1] += "; " + item
            else:
                segs.append(f"{r['who']} {item}" if r.get("who") else item)
            prev = a
        return f"{REPLY_MARK} " + " · ".join(segs) + tail

    end = f". {fate}"
    if not units:
        return []
    if len(text(units, end, compact=False)) <= limit:
        return [text(units, end, compact=False)]
    if len(text(units, end)) <= limit:  # the shorter wording, before a second message
        return [text(units, end)]
    out, rest = [], units
    while len(out) < most - 1 and len(rest) > 1:  # (the last message keeps at least one move)
        k = min(len(rest) - 1, max([k for k in range(1, len(rest)) if len(text(rest[:k], " …")) <= limit] or [1]))
        out.append(text(rest[:k], " …"))
        rest = rest[k:]
    if len(text(rest, end)) <= limit:
        return out + [text(rest, end)]
    for k in range(len(rest) - 1, -1, -1):
        last = text(rest[:k], f" · and {len(rest) - k} more{end}") if k else (
            f"{REPLY_MARK} {len(rest)} more move{'s' * (len(rest) != 1)} landed{end}")
        if len(last) <= limit:
            return out + [last]
    return out


def lines_from_log(entries: list[dict], flatline: int, gen_seconds: int, burst: int = 3) -> list[str]:
    """Pinned-comment lines for a whole log, oldest first (effects matched by gen
    and command). A run with more than `burst` comments gets one summary line."""
    effects = {}
    for e in entries:
        if e["type"] == "effect":
            effects.setdefault((e["gen"], e["command"]), e)
    out, run = [], []

    def flush():
        injs = [e for e in run if e["type"] == "injection"]
        effs = [effects[(e["gen"], e["command"])] for e in injs if (e["gen"], e["command"]) in effects]
        grouped = len(injs) > burst
        for e in run:
            if grouped and e["type"] == "injection":
                if e is injs[0]:
                    line = f"gen {e['gen']:,}: {len(injs)} comments"
                    if effs:
                        line += effect_suffix({**effs[0], "after": effs[-1]["after"]}, flatline, gen_seconds)
                    out.append(line)
                continue
            line = event_line(e)
            if line and e["type"] == "injection" and e["changed"] and (e["gen"], e["command"]) in effects:
                line += effect_suffix(effects[(e["gen"], e["command"])], flatline, gen_seconds)
            if line:
                out.append(line)
        run.clear()

    for e in entries:
        if e["type"] == "tick":
            flush()
        elif e["type"] in ("injection", "phase"):
            run.append(e)
    flush()
    return out


def pinned_status(u: Universe, gen_seconds: int = GEN_SECONDS, stuck_gen: int | None = None,
                  horizon_gens: int | None = None) -> str:
    if u.phase == DIED:
        return f"DIED at generation {u.died_gen:,}: its universe got stuck in a loop"
    if u.phase == FLATLINING:
        return (f"FLATLINING · this little world is stuck in a loop: it dies in "
                f"{coarse_left(u.gens_left() * gen_seconds)} unless a comment breaks it")
    if u.phase == CONTESTED:
        if stuck_gen is not None:
            return (f"A COMMENT BROKE THE LOOP · this little world now dies in "
                    f"{coarse_left((stuck_gen + u.flatline_gens - u.generation) * gen_seconds)} if nobody comments")
        return (f"CONTESTED · a comment broke the loop. If it's still changing in "
                f"{coarse_left(u.gens_left() * gen_seconds)}, it lives")
    if stuck_gen is not None:
        when = coarse_left((stuck_gen + u.flatline_gens - u.generation) * gen_seconds)
    elif horizon_gens is not None:
        when = f"{(horizon_gens + u.flatline_gens) * gen_seconds // 86400}+ days"
    else:
        return "ALIVE"
    return f"ALIVE · this little world dies in {when} if nobody comments"


DEMO_HOLD = 6  # generations a burst's film holds its first cells, and its last, so the loop reads
DEMO_RANDOM_SEED = 2  # a random 5x5 patch ("say anything") that is still busy after 28 generations
_DEMOS: dict = {}


def demo(name: str, box: int = 9, gens: int = 28) -> list:
    """What a move does, as a little film of box x box grids: its first cells
    for DEMO_HOLD frames, `gens` generations, then its last for DEMO_HOLD. Every
    film is the same length, so side by side they all start again together and
    you see how each one begins. A glider, a block and a blinker live on their
    own little torus (the glider wraps round); the bursts (rpent, acorn,
    "random": the patch a message without a command adds, and "cells": a T of
    four that becomes four blinkers) grow out of their box into a bigger world."""
    key = (name, box, gens)
    if key in _DEMOS:
        return _DEMOS[key]
    if name == "random":
        rng = np.random.default_rng(DEMO_RANDOM_SEED)
        cells = [(x, y) for y in range(5) for x in range(5) if rng.random() < 0.5]
    elif name == "cells":
        cells = [(0, 0), (1, 0), (2, 0), (1, 1)]
    else:
        cells = life.PATTERNS[name]
    small = name.startswith("glider") or name in ("block", "blinker")
    world = box if small else 4 * box
    pw, ph = max(x for x, _ in cells) + 1, max(y for _, y in cells) + 1
    g = life.mask(life.place(cells, (world - pw) // 2, (world - ph) // 2, (world, world)), (world, world))
    o = (world - box) // 2
    frames = []
    for _ in range(gens + 1):
        frames.append(g[o:o + box, o:o + box].copy())
        g = life.step(g)
    frames = [frames[0]] * DEMO_HOLD + frames[1:] + [frames[-1]] * DEMO_HOLD
    _DEMOS[key] = frames
    return frames


def quiet_spot(grid, win_w: int = 24, win_h: int = 14) -> tuple[int, int]:
    """Top-left (x, y) of the emptiest win_w x win_h window (wrapping), for suggestions."""
    h, w = grid.shape
    padded = np.pad(grid, ((0, win_h), (0, win_w)), mode="wrap").astype(np.int32)
    c = padded.cumsum(0).cumsum(1)
    c = np.pad(c, ((1, 0), (1, 0)))
    sums = c[win_h:win_h + h, win_w:win_w + w] - c[:h, win_w:win_w + w] - c[win_h:win_h + h, :w] + c[:h, :w]
    y, x = np.unravel_index(np.argmin(sums), sums.shape)  # first minimum: deterministic
    return int((x + win_w // 2 - 3) % w), int((y + win_h // 2 - 1) % h)


def quiet_spots(grid, n: int, win_w: int = 24, win_h: int = 14) -> list[tuple[int, int]]:
    """n spots like quiet_spot, each in a different quiet window (so examples don't all share one)."""
    h, w = grid.shape
    g = grid.astype(np.int32).copy()
    out = []
    for _ in range(n):
        x, y = quiet_spot(g, win_w, win_h)
        out.append((x, y))
        ys, xs = np.arange(y - win_h, y + win_h) % h, np.arange(x - win_w // 2, x + win_w // 2) % w
        g[np.ix_(ys, xs)] += 1000  # taken: the next one is elsewhere
    return out


def suggestion(u: Universe) -> str:
    x, y = quiet_spot(u.grid)
    pattern = ("acorn", "rpent", "glider")[(u.generation // 180) % 3]
    color = commands.COLORS[(u.generation // 540) % len(commands.COLORS)]  # so people see they can paint
    return f"{pattern} {x},{y} {color}"


# Leads with the distinction viewers miss: the video is a fixed recording, the
# universe is the thumbnail (and the live page).
INTRO_MAIN = ("The video is the explainer. The universe itself lives in this video's thumbnail, on the 24/7 "
              "live stream and on the live page (links at the bottom), and the title counts down to its death. "
              "Every comment drops dots into it (up to 3 moves per person every 2 minutes; replies count too).")
INTRO_EXTRA = ("This Short is a replay, but its world is alive right now: every comment here drops dots into the live world "
               "within minutes (up to 3 moves per person every 2 minutes; replies count too). Watch your move land on the 24/7 live "
               "stream, the linked video's thumbnail or the live page below. If nobody comments, it dies.")


LEADERS = 3  # names in each line of the leaderboard
LEADER_MIN_GENS = 30  # an hour of life given or taken, to be on it


def leaders(scores: dict, k: int = LEADERS, min_gens: int = LEADER_MIN_GENS) -> tuple[list, list]:
    """(savers, killers): [(generations, keyed author)], biggest first."""
    up = sorted(((s[0], a) for a, s in scores.items() if s[0] >= min_gens), key=lambda t: (-t[0], t[1]))[:k]
    down = sorted(((s[0], a) for a, s in scores.items() if s[0] <= -min_gens), key=lambda t: (t[0], t[1]))[:k]
    return up, down


def leaderboard(up: list, down: list, names: dict, gen_seconds: int, covers: str = "") -> list[str]:
    """'Gave it the most time today (Thu, Day 5): @ann +6d 2h · …' and 'Took the most time …: …',
    from leaders(); `covers` says which day (or "(all time)")."""
    def who(a):
        return " ".join((names.get(a) or "").split())[:40] or "someone"

    def entry(g, a):
        span = short_span(abs(g) * gen_seconds)
        return f"{who(a)} {'+' if g > 0 else '−'}{span[:-3] if span.endswith(' 0h') else span}"
    lines = []
    if up:
        lines.append(f"Gave it the most time{' ' + covers if covers else ''}: " + " · ".join(entry(g, a) for g, a in up))
    if down:
        lines.append(f"Took the most time{' ' + covers if covers else ''}: " + " · ".join(entry(g, a) for g, a in down))
    return lines


def with_author(line: str, author: str | None, names: dict) -> str:
    """'gen 2,051 · @kyle: random 5x5 at 28,71 · …': who made a move, when known.
    `author` is a keyed author, "chat:" + one for a live-chat move, or None."""
    if not author:
        return line
    chat = author.startswith("chat")
    name = " ".join((names.get(author.removeprefix("chat:")) or "").split())[:40]
    tag = f"{name} (live chat)" if chat and name else "live chat" if chat else name
    head, sep, rest = line.partition(": ")
    return f"{head} · {tag}: {rest}" if tag and sep else line


MOVE_GEN = re.compile(r"gen ([\d,]+)")


def line_gen(line: str) -> int | None:
    """The generation a "Latest moves" line happened at: 'gen 2,316: …' → 2316."""
    m = MOVE_GEN.search(line)
    return int(m.group(1).replace(",", "")) if m else None


def with_time(line: str, launch_time: float, gen_seconds: int = GEN_SECONDS) -> str:
    """'Wed 5:18 AM ET · gen 2,316: …': when a "Latest moves" line happened. A
    move lands in the generation it was sent in, so this is within one
    generation of when its comment came in."""
    m = MOVE_GEN.search(line)
    if not m:
        return line
    when = _at(launch_time, line_gen(line), gen_seconds, "%a %I:%M %p ET")
    return f"{line[:m.start()]}{when} · {line[m.start():]}"


GOAL_DATE = (2027, 1, 1)  # GOAL_2027: "Can it live to see 2027?" (Jan 1, 2027 is about Day 55)


def goal_line(now: float, u: Universe) -> str | None:
    """'Can we keep it alive until 2027? 21 days to go!' (days by New York's calendar), or None once it is 2027
    there or the universe has died."""
    import datetime as dt
    from zoneinfo import ZoneInfo
    days = (dt.date(*GOAL_DATE) - dt.datetime.fromtimestamp(now, ZoneInfo(THUMB_TZ)).date()).days
    if days <= 0 or u.phase == DIED:
        return None
    return f"Can we keep it alive until 2027? {days} day{'s' * (days != 1)} to go!"


def pinned_text(status: str, recent: list[str], suggest: str | None = None, link: bool = True,
                main: bool = True, stamp: str | None = None, board: list[str] | None = None,
                counts: tuple[int, int] | None = None, paste: str | None = None, act_first: bool = False,
                goal: str | None = None) -> str:
    """The self-updating status comment. `main` is the video whose title and
    thumbnail show the universe; other videos (a Short) only feed it comments.
    `stamp` (when it was written) shows readers that it updates itself. `paste`:
    a tested move's line (savemove.line), in place of the quiet-corner suggestion.
    `act_first` (PINNED_ORDER): the deadline, then what to type or paste, the stream, then the
    move log, and the explanation after them (the same lines, reordered). `goal`: a line
    right under the status (goal_line)."""
    first = f"{status} · updated {stamp}" if stamp else status
    if not status.startswith("DIED"):
        first = f"{HOOK}\n{first}"
    if goal:
        first += "\n" + goal
    act = (paste if paste else
           f"Want to join in? Comment: {suggest} (a quiet corner right now)" if suggest else None)
    if act:  # "usually": the replies are capped (replies.REPLY_MAX a day)
        act += "\nOr just say anything. A bot will usually reply with what your comment did."
    watch = f"Watch it live, 24/7, with sound, and see your comment land: {STREAM_URL}"
    intro = INTRO_MAIN if main else INTRO_EXTRA
    so_far = (f" · {counts[0]:,} comment{'s' * (counts[0] != 1)} so far, {counts[1]:,} today"
              if counts and counts[0] else "")  # every one read, including any skipped
    log = [f"Latest moves{so_far} (time it had left: before → after):"]
    log += [f"• {r.removeprefix('🫀 ')}" for r in recent] or ["• none yet. Be the first!"]
    if act_first:
        lines = [first] + ([act] if act else []) + [watch, ""] + log + [""]
        if board:
            lines += board + [""]
        lines.append(intro)
    else:
        lines = [first, intro, ""]
        if board:  # who gave it the most life, and who took the most (every video and the live chat)
            lines += board + [""]
        lines += log + [""] + ([act] if act else [])
    if not act_first:
        lines.append(watch)
    lines.append(f"Test a move before you post it, or rewind every move: {LIVE_ADDRESS}" if link
                 else "Rewind every move: the address is at the end of the video.")
    return "\n".join(lines)
