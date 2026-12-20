"""Turn a comment into the cells it injects.

Grammar (case-insensitive; the earliest valid command anywhere in the text wins):

    glider x,y [ne|nw|se|sw]     default direction se
    block x,y | blinker x,y | rpent x,y | acorn x,y    ("square" is another word for block)
    eheptomino x,y | multum x,y | hook x,y | herschel x,y   the race Short's shapes (RACE_PICKS)
    cells x,y x,y ...            1 to 25 cells
    random x,y                   a 5x5 random patch (below), its top-left at x,y

A pattern's x,y may also be written "x y", "xXy", "x×y", "x;y", "x.y" or "(x, y)", and
after "at" ("acorn 15x15", "glider 10 20 ne", "block at 45 35"), since people write them
that way; `cells` needs commas.
`random` also takes "random at x,y" and the move list's own "random 5x5 at x,y";
"random 5x5" alone is the size, not a spot.

(x, y) is the top-left of the pattern's bounding box; x in 0..W-1, y in 0..H-1
(0..127 and 0..71 on the first universe's 128x72 board), origin top-left. Patterns that run past an edge wrap. A command with any
coordinate out of range, or a `cells` list longer than 25, is invalid and
ignored.

A comment with no valid command but a place on its own, "x,y" with a comma
("8, 56 red", "(8,56)"; not "1,000", "-1,5" or "1,2,3"), puts its move there:
the pattern named anywhere in it ("glider red 8,56", "a block at 10,20"), or
else its random patch (below). People write a place like that and expect it
to count (Nov 25: "8, 56 red" and "1,1 red" in the live chat).
A place written another way ("45x35", "45×35", "45 35", "45;35", "(45 35)") counts
too, but only when that is all the comment says besides pattern names, colors,
"black", "at" and "random" ("45x35 blue", "12 7 pink", "blue 45;35"; Dec 12: "45x35
blue" on a Short landed at a random spot): numbers in a sentence ("top 10 50 cent
songs") stay a plain message.
A comment with no valid command but a pattern's name on its own, with no
number after it ("block", "glider ne", "acorn red"), places that pattern (the
first such name) at its place, or the spot (x, y) below; a glider heads se unless
a direction follows its name. A comment with neither injects a 5x5 random patch,
at its place, or at (x, y):

    d = BLAKE2b-256((comment_id + text).encode("utf-8"))
    x = int.from_bytes(d[0:2], "big") % W     (W x H: the board size, 128 x 72 at first)
    y = int.from_bytes(d[2:4], "big") % H
    bits = int.from_bytes(d[4:8], "big")
    cell (i % 5, i // 5) of the patch is alive iff bit i of `bits` is 1, i = 0..24

`text` is the comment text exactly as the API returned it (textFormat=plainText).
"random x,y" makes the same patch from the same bits, at the x,y it names.

A time anywhere in the text ("in 1h", "1 hr", "in 30 min", "90 minutes"; the
first one wins, at most MAX_DELAY_S) schedules the move to land that long after
the comment was posted; it is taken out before the command is read, so
"rpent 1 hr" is an rpent.

A color word anywhere in the text (red orange yellow blue purple pink cyan;
the first one wins) paints the move's cells. Paint is only how cells look: it
never changes which cells live (see life.paint_step). Unpainted cells are
green; dead ones are the dark background.

"black" with a named pattern ("glider 40,20 black", "block black") erases
instead: the living cells under the shape die (they are only dead: life can
grow back into them). The five patterns erase, and so does a random patch
when the comment says "random" ("random 40,20 black", "random black": its
live cells, about 12 of the 25). A comment that says black but names none
(a plain message's patch, or "cells") adds cells as usual, so nobody erases by
accident or a 25-cell swath of their choosing at once.
(admission also lets each person land one eraser per generation.)

A short comment that is just a pick, one number 1 to 4 and no other number or
pattern name ("2", "I said 3!", "number 4 pink", "#1"), hatches that shape of the
latest race Short (RACE_PICKS, in its tiles' order) at the comment's spot (x, y)
above: the Shorts ask "Comment 1, 2, 3 or 4." and the guess is the move.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace

import life

MAX_CELLS = 25
SHAPES = ("snowflake", "star", "heart", "smiley", "tree", "ring", "cross")  # shape words (Dec 19), life.PATTERNS
_SHAPE_ALT = r"snowflake|star|heart|smiley|tree|ring|cross"
_SHAPES_PLURAL_RE = re.compile(rf"\b({_SHAPE_ALT})s\b", re.IGNORECASE | re.ASCII)  # "hearts": a heart
# a place written with its letters (Dec 19: "Block x31, y48 Pink" landed somewhere else)
_XY_RE = re.compile(r"\bx\s*[:=]?\s*([0-9]+)\s*[,;]?\s*(?:and\s+)?y\s*[:=]?\s*([0-9]+)\b", re.IGNORECASE | re.ASCII)
# emoji people type for a shape word: read as the word (parse)
EMOJI = {"❄": "snowflake", "⭐": "star", "🌟": "star", "★": "star", "❤": "heart", "♥": "heart", "💙": "heart",
         "🩵": "heart", "💜": "heart", "🙂": "smiley", "😊": "smiley", "😀": "smiley", "☺": "smiley", "🌲": "tree",
         "🎄": "tree", "⭕": "ring", "💍": "ring", "✝": "cross", "➕": "cross"}
_COORD = r"([0-9]+)\s*,\s*([0-9]+)"
# "15,15", "15x15", "15X15", "15×15", "15 15", "15;15", "15.15", "(15, 15)"
_PATTERN_COORD = r"(?:\(\s*)?([0-9]+)\s*(?:,|;|\.|x|×|\s)\s*([0-9]+)(?:\s*\))?"
_PATTERN_RE = re.compile(  # ... and after "at": "block at 45 35"
    rf"\b(glider|block|square|blinker|rpent|acorn|eheptomino|multum|hook|herschel|{_SHAPE_ALT})\s+(?:at\s+)?{_PATTERN_COORD}"
    rf"(?:\s+(ne|nw|se|sw)\b)?",
    re.IGNORECASE | re.ASCII,
)
# "random 46 56", "random at 46,56", "random 5x5 at 46,56" (the move list's words); "random 5x5" alone is no spot
_RANDOM_RE = re.compile(rf"\brandom\s+(?:5\s*[x×]\s*5\s+(?:at\s+)?|at\s+)?(?!5\s*[x×]\s*5\b){_PATTERN_COORD}",
                        re.IGNORECASE | re.ASCII)
_CELLS_RE = re.compile(rf"\bcells((?:\s+{_COORD})+)", re.IGNORECASE | re.ASCII)
# a pattern's name with no number after it (any digits, so "block ١,٢" is not one, nor "acorn -1,5")
_BARE_RE = re.compile(rf"\b(glider|block|square|blinker|rpent|acorn|{_SHAPE_ALT})\b(?!\s*[-+]?\s*\d)(?:\s+(ne|nw|se|sw)\b)?", re.IGNORECASE)
# a place on its own, "8,56" or "8, 56" or "(8, 56)": not part of a longer number or list ("1,000", "-1,5", "1,2,3")
_NUM = r"(0|[1-9][0-9]{0,2})"
_PLACE_RE = re.compile(rf"(?<![\w.,+\-]){_NUM}\s*,\s*{_NUM}(?![\w.,])", re.ASCII)
_PAIR_RE = re.compile(_COORD, re.ASCII)
# a place written another way, "45x35", "45×35", "45 35", "45;35", "(45 35)": only in a comment that says nothing else
# (loose_place); not part of a longer number or list
_LOOSE_RE = re.compile(rf"(?<![\w.,;+\-])(?:\(\s*)?{_NUM}\s*(?:,|;|x|×|\s)\s*{_NUM}(?:\s*\))?(?![\w.,;])",
                       re.IGNORECASE | re.ASCII)
COLORS = ("red", "orange", "yellow", "blue", "purple", "pink", "cyan")  # paint 1..7 (0: unpainted)
_COLOR_RE = re.compile(rf"\b({'|'.join(COLORS)})\b", re.IGNORECASE | re.ASCII)
ALIASES = {"square": "block"}  # other words people use for a pattern ("blue square": a blue block)
ERASE = "black"  # with a named pattern: its cells die instead (Command.erase)
ERASERS = ("glider", "block", "blinker", "rpent", "acorn", *SHAPES)  # what "black" works with, and "random" said in words (not cells)
_RANDOM_WORD_RE = re.compile(r"\brandom\b", re.IGNORECASE | re.ASCII)
# What "1".."4" hatch: the latest race Short's shapes, in its tiles' order (life.PATTERNS). A new race: change this.
RACE_PICKS = ("eheptomino", "multum", "hook", "herschel")
_PICK_TOKEN_RE = re.compile(r"[a-z]+|[0-9]+", re.IGNORECASE | re.ASCII)
_ANY_NAME_RE = re.compile(rf"\b(glider|block|square|blinker|rpent|acorn|eheptomino|multum|hook|herschel|random|cells|{_SHAPE_ALT})\b",
                          re.IGNORECASE | re.ASCII)
MAX_PICK_WORDS = 6
_ERASE_RE = re.compile(rf"\b{ERASE}\b", re.IGNORECASE | re.ASCII)
MAX_DELAY_S = 24 * 3600  # a move can be scheduled up to a day ahead
_DELAY_RE = re.compile(r"\b(?:in\s+)?([0-9]{1,4})\s*(hours?|hrs?|h|minutes?|mins?|m)\b", re.IGNORECASE | re.ASCII)


@dataclass(frozen=True)
class Command:
    kind: str  # glider | block | blinker | rpent | acorn | cells | random
    cells: tuple[tuple[int, int], ...]  # absolute, wrapped, sorted, unique
    desc: str  # canonical text, e.g. "glider 10,20 se" or "random 5x5 at 3,4"
    color: str | None = None  # a word from COLORS, or None (unpainted)
    delay_s: int = 0  # scheduled to land this long after it was posted (0: at once)
    erase: bool = False  # "black": the cells under it die instead of coming alive


# Asking for a move instead of making one (Dec 15, the owner: people "won't know what to type" and should be able to
# ask): a short message that is only that ("help", "hint", "?", "best move?", "what should I type?", "any ideas?").
# It lands no cells (asking for advice never costs the world time); replies.py answers it with a move just tested.
_ASK_RE = re.compile(r"""^\W*(?:
      help(?:\s+(?:me|pls|please))?|hint|tips?|ideas?|suggestions?|advice|\?+
    | (?:any|got\s+any)\s+(?:tips|ideas|suggestions|advice)
    | (?:what(?:'s|\s+is)?\s+)?(?:a\s+|the\s+)?(?:best|good|right)\s+move
    | what\s+(?:should|do|can|to)\s+(?:i\s+)?(?:type|comment|write|say|put|play|do)(?:\s+(?:here|now|next|to\s+(?:help|save\s+it)))?
    | what\s+(?:do\s+)?i\s+(?:type|comment|write|say)
    | suggest\s+(?:a\s+)?move | how\s+(?:do\s+i|to)\s+(?:play|help|save\s+it)
)\W*$""", re.IGNORECASE | re.VERBOSE)
ASK_MAX_CHARS = 60


def asks(text: str) -> bool:
    """A message asking what move to make, and nothing else: no pattern name, number, color or "black" (chatter),
    so "help glider" is still a glider and "what should I type, 40,20?" is a move at 40,20."""
    t = text.strip()
    return len(t) <= ASK_MAX_CHARS and chatter(t) and bool(_ASK_RE.match(t))


def chatter(text: str) -> bool:
    """Words with nothing a move is made of: no pattern name, no number, no color, no "black" ("thanks!",
    "cool"). Anything still plays as a top-level comment; only a reply to the bot's own reply is held to this."""
    return not (_ANY_NAME_RE.search(text) or re.search(r"[0-9]", text) or _COLOR_RE.search(text) or _ERASE_RE.search(text))


def _in_range(x: int, y: int, shape) -> bool:
    h, w = shape
    return 0 <= x < w and 0 <= y < h


def _norm(cells) -> tuple[tuple[int, int], ...]:
    return tuple(sorted(set(cells)))


def _candidates(text: str, shape, comment_id: str = "", whole: str = ""):
    """Yield (start_offset, Command | None) for every command-shaped match.
    `whole`: the comment's full text, which a random patch's bits come from."""
    for m in _PATTERN_RE.finditer(text):
        kind, x, y = ALIASES.get(m.group(1).lower(), m.group(1).lower()), int(m.group(2)), int(m.group(3))
        if not _in_range(x, y, shape):
            yield m.start(), None
            continue
        if kind == "glider":
            direction = (m.group(4) or "se").lower()
            cells = life.place(life.PATTERNS[f"glider_{direction}"], x, y, shape)
            yield m.start(), Command(kind, _norm(cells), f"glider {x},{y} {direction}")
        else:
            cells = life.place(life.PATTERNS[kind], x, y, shape)
            yield m.start(), Command(kind, _norm(cells), f"{kind} {x},{y}")
    for m in _CELLS_RE.finditer(text):
        pairs = [(int(a), int(b)) for a, b in _PAIR_RE.findall(m.group(1))]
        if len(pairs) > MAX_CELLS or not all(_in_range(x, y, shape) for x, y in pairs):
            yield m.start(), None
            continue
        desc = "cells " + " ".join(f"{x},{y}" for x, y in pairs)
        yield m.start(), Command("cells", _norm(pairs), desc)
    for m in _RANDOM_RE.finditer(text):
        x, y = int(m.group(1)), int(m.group(2))
        yield m.start(), (random_patch(comment_id, whole or text, shape, at=(x, y)) if _in_range(x, y, shape) else None)


def _spot(comment_id: str, text: str, shape) -> tuple[int, int, bytes]:
    """Where a comment without coordinates lands, and the digest it came from."""
    d = hashlib.blake2b((comment_id + text).encode("utf-8"), digest_size=32).digest()
    h, w = shape
    return int.from_bytes(d[0:2], "big") % w, int.from_bytes(d[2:4], "big") % h, d


def place(text: str, shape=(life.H, life.W)) -> tuple[int, int] | None:
    """The first place written on its own ("8, 56") that is on the board, or None."""
    for m in _PLACE_RE.finditer(text):
        x, y = int(m.group(1)), int(m.group(2))
        if _in_range(x, y, shape):
            return x, y
    return None


# What a comment may say besides one place for that place to count when written loosely (loose_place)
_GRAMMAR_WORDS = frozenset({"glider", "block", "square", "blinker", "rpent", "acorn", "eheptomino", "multum", "hook",
                            "herschel", *SHAPES, "random", "ne", "nw", "se", "sw", "at", ERASE, *COLORS})


def loose_place(text: str, shape=(life.H, life.W)) -> tuple[int, int] | None:
    """A place written another way than "x,y" ("45x35", "45×35", "45 35", "45;35", "(45 35)"), but only in a comment
    that is nothing else but pattern names, colors, "black", "at" and "random" (and punctuation or emoji): "45x35 blue",
    "12 7 pink". Anything else (another number, any other word) and its numbers are not a place: None."""
    t = re.sub(r"\brandom\s+5\s*[x×]\s*5\b", "random", text, flags=re.IGNORECASE)  # "random 5x5" is a size
    found = list(_LOOSE_RE.finditer(t))
    if len(found) != 1:
        return None
    m = found[0]
    rest = t[:m.start()] + " " + t[m.end():]
    if any(w.lower() not in _GRAMMAR_WORDS for w in re.findall(r"[^\W_]+", rest)):  # words and numbers, any script
        return None
    x, y = int(m.group(1)), int(m.group(2))
    return (x, y) if _in_range(x, y, shape) else None


def bare_pattern(comment_id: str, text: str, shape=(life.H, life.W), at: tuple[int, int] | None = None) -> Command | None:
    """The first pattern named without coordinates, placed at `at` or else the comment's spot, or None."""
    m = _BARE_RE.search(text)
    if not m:
        return None
    kind = ALIASES.get(m.group(1).lower(), m.group(1).lower())
    x, y = at if at is not None else _spot(comment_id, text, shape)[:2]
    if kind == "glider":
        direction = (m.group(2) or "se").lower()
        return Command(kind, _norm(life.place(life.PATTERNS[f"glider_{direction}"], x, y, shape)),
                       f"glider {x},{y} {direction}")
    return Command(kind, _norm(life.place(life.PATTERNS[kind], x, y, shape)), f"{kind} {x},{y}")


def pick(text: str) -> str | None:
    """The race shape a comment picks: a lone 1..4 in a short comment with no other number or pattern name, or None."""
    words = _PICK_TOKEN_RE.findall(text)
    nums = [w for w in words if w.isdigit()]
    if len(words) > MAX_PICK_WORDS or len(nums) != 1 or nums[0] not in ("1", "2", "3", "4") or _ANY_NAME_RE.search(text):
        return None
    return RACE_PICKS[int(nums[0]) - 1]


def picked(comment_id: str, text: str, shape=(life.H, life.W)) -> Command | None:
    """The picked race shape (pick), at the comment's spot, or None."""
    kind = pick(text)
    if kind is None:
        return None
    x, y = _spot(comment_id, text, shape)[:2]
    return Command(kind, _norm(life.place(life.PATTERNS[kind], x, y, shape)), f"{kind} {x},{y}")


def random_patch(comment_id: str, text: str, shape=(life.H, life.W), at: tuple[int, int] | None = None) -> Command:
    """The comment's 5x5 random patch, at its spot or at `at` ("random x,y")."""
    x, y, d = _spot(comment_id, text, shape)
    if at is not None:
        x, y = at
    bits = int.from_bytes(d[4:8], "big")
    offsets = [(i % 5, i // 5) for i in range(25) if (bits >> i) & 1]
    return Command("random", _norm(life.place(offsets, x, y, shape)), f"random 5x5 at {x},{y}")


def parse(comment_id: str, text: str, shape=(life.H, life.W)) -> Command:
    """The command a comment injects. Never fails: falls back to a random patch."""
    text = "".join(f" {EMOJI[ch]} " if ch in EMOJI else ch for ch in text)  # "❄️ 40,20": a snowflake
    text = _SHAPES_PLURAL_RE.sub(r"\1", text)
    text = _XY_RE.sub(r"\1,\2", text)  # "x31, y48", "x=31 y=48", "x: 31 y: 48": the place 31,48
    delay, m = 0, _DELAY_RE.search(text)
    words = text
    if m:  # the time comes out first, so its number is never read as a coordinate
        n, unit = int(m.group(1)), m.group(2).lower()
        delay = min(MAX_DELAY_S, n * (3600 if unit.startswith("h") else 60))
        words = text[:m.start()] + " " + text[m.end():]
    valid = [(pos, cmd) for pos, cmd in _candidates(words, shape, comment_id, text) if cmd is not None]
    if valid:
        cmd = min(valid, key=lambda pc: pc[0])[1]
    else:  # no command: at the place it names, if any ("8, 56 red"), the pattern it names or its random patch
        at = place(words, shape) or loose_place(words, shape)
        cmd = (bare_pattern(comment_id, words, shape, at) or (picked(comment_id, words, shape) if at is None else None)
               or random_patch(comment_id, text, shape, at=at))
    named = cmd.kind in ERASERS or (cmd.kind == "random" and _RANDOM_WORD_RE.search(words))
    if named and _ERASE_RE.search(words):  # only a pattern named in words erases: never by accident
        return replace(cmd, erase=True, delay_s=delay)
    c = _COLOR_RE.search(text)
    return replace(cmd, color=c.group(1).lower() if c else None, delay_s=delay)
