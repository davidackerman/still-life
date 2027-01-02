"""A tested move to paste (SAVE_MOVE, a repository variable; off by default).

The status comments suggest a move ("Try one: rpent 28,6 orange (a quiet corner right now)"). This
tries candidates instead (gliders, acorns and rpents in the quiet corners and next to the action), each
with the real injection and the real forecast, and suggests the one that gives the universe the most
time if nobody else comments: "Want to save it? Comment this to give it more time: glider 88,12 se (adds about 2-3 days if
it lands within the hour and nobody else comments; tested Fri 3:14 PM ET, and it depends on when it
lands)". The future of a Game of Life board turns on single cells, so the best are tested again landing at
every other generation of the hour, and the line claims only what held at all of them. If no
candidate adds time at all of them, the status comments keep the quiet-corner suggestion.

CPU: one forecast is ~45 us a generation here (an i9-7900X; GitHub's runners are about as fast to 1.5x
slower), up to CANDIDATE_GENS generations each. A search stops at BUDGET_S of wall-clock time whatever
the machine (then it uses what it has tried), and runs only when a status comment is about to be
written and the board changed since the last search (a move landed, or the phase changed) or that
search is over REUSE_S old: never on the runs that write nothing. Display only: the simulation never
sees any of this.
"""

from __future__ import annotations

import copy
import time

import numpy as np

import commands
import render
from universe import ALIVE, DIED, FLATLINING, Universe

CANDIDATES = 48  # moves tried at the first landing time
# Landing times tested, in generations from now: every one of the next hour (three of them until Jan 1, 2027: a move
# that added 18 hours or more at all three cost time at 7 of the 30).
OFFSETS = tuple(range(1, 31))
CANDIDATE_GENS = 15000  # how far each candidate's forecast looks (~21 days): beyond it, "at least"
BUDGET_S = 25.0  # wall-clock seconds for one search (the run's limit is 45 s on a GitHub runner)
REUSE_S = 10 * 60  # a search is reused for status comments written this soon after it, on the same board
QUIET = 6  # quiet corners, each with an acorn, an rpent and a glider
NEAR = 10  # live cells, each with a glider aimed at it, an acorn and an rpent beside it


def candidates(grid: np.ndarray, seed: int, n: int = CANDIDATES) -> list[str]:
    """Moves to try, as a viewer would type them: quiet corners and next to the action, interleaved
    (so a search cut short by its budget still tried some of each). Deterministic for a board."""
    h, w = grid.shape
    rng = np.random.default_rng(seed)
    dirs = ("se", "sw", "ne", "nw")
    quiet = []
    for i, (x, y) in enumerate(render.quiet_spots(grid, QUIET)):
        quiet += [f"acorn {x},{y}", f"rpent {x},{y}", f"glider {x},{y} {dirs[i % 4]}"]
    near = []
    ys, xs = np.nonzero(grid)
    for _ in range(NEAR if len(xs) else 0):
        j = int(rng.integers(len(xs)))
        dx, dy = (int(rng.integers(3, 9)) * int(rng.choice((-1, 1))) for _ in range(2))
        x, y = int(xs[j] + dx) % w, int(ys[j] + dy) % h
        toward = ("n" if dy > 0 else "s") + ("w" if dx > 0 else "e")  # a glider heading back at that cell
        near += [f"glider {x},{y} {toward}", f"acorn {x},{y}", f"rpent {x},{y}"]
    out = []
    for i in range(max(len(quiet), len(near))):
        for lst in (near, quiet):
            if i < len(lst) and lst[i] not in out:
                out.append(lst[i])
    return out[:n]


def _stuck(v: Universe, gens: int) -> int | None:
    """When `v` would be stuck in a loop if nobody comments (in a countdown: when it dies, less the
    countdown), or None if not within `gens` (engine.comment_effects' measure)."""
    if v.phase == ALIVE:
        return v.forecast_stuck(gens)
    death = v.forecast_death(gens)
    return None if death is None else death - v.flatline_gens


def _end(stuck: int | None, gen: int, horizon: int) -> tuple[int, bool]:
    """(where the time left ends, capped at the horizon; whether it was capped)."""
    if stuck is None or stuck > gen + horizon:
        return gen + horizon, True
    return stuck, False


def search(u: Universe, forecast: dict | None, now: float, budget_s: float | None = None,
           horizon: int | None = None, clock=time.monotonic) -> dict:
    """Try the candidates and return the record the status comments show (state: game data only):
    {"key", "at", "gen", "move" (None: nothing added time), "gains" (generations, per landing time),
    "capped" (a gain is only a lower bound), "tried", "secs"}."""
    start = clock()
    budget_s = BUDGET_S if budget_s is None else budget_s
    horizon = CANDIDATE_GENS if horizon is None else horizon
    key = [u.history_base, u.phase]
    rec = {"key": key, "at": now, "gen": u.generation, "move": None, "gains": [], "capped": False, "tried": 0}
    if u.phase == DIED:
        return rec
    seed = int.from_bytes(u.hash[:4], "big")
    shape = u.grid.shape
    bases = []  # (offset, the universe then, where its time left ends, capped) with nobody commenting
    for off in OFFSETS:
        b = copy.deepcopy(u)
        b.advance_to(u.generation + off)
        if b.phase == DIED:
            break
        if off == OFFSETS[0]:  # (the same future for all of them: no comment in between)
            f = forecast or {}
            known = b.phase == ALIVE and u.phase == ALIVE and f.get("key") == key and "stuck_gen" in f
            stuck = f["stuck_gen"] if known else _stuck(b, horizon)
        bases.append((off, b, *_end(stuck, b.generation, horizon)))
    if not bases:
        return rec

    def gain(text: str, k: int) -> tuple[int, bool]:
        off, b, before, capped_before = bases[k]
        cmd = commands.parse("save-move", text, shape)
        probe = copy.deepcopy(b)
        probe.inject([{"command": cmd.desc, "cells": [list(c) for c in cmd.cells]}])
        after, capped = _end(_stuck(probe, horizon), probe.generation, horizon)
        return after - before, capped

    tried = []  # (gain at the first landing time, capped, move)
    for text in candidates(u.grid, seed):
        if clock() - start > budget_s:
            break
        g, c = gain(text, 0)
        tried.append((g, c, text))
    rec["tried"] = len(tried)
    best = None
    for g0, c0, text in sorted(tried, key=lambda t: -t[0]):  # most fail within a few landing times: cheap to rule out
        if g0 <= (min(best[0]) if best else 0):  # its worst can't beat the best one's
            break
        gains, capped = [g0], c0
        for k in range(1, len(bases)):
            if clock() - start > budget_s:
                gains = None  # not tested at every landing time: no claim
                break
            g, c = gain(text, k)
            if g <= (min(best[0]) if best else 0):  # it fails, or can't beat the best one
                gains = None
                break
            gains.append(g)
            capped = capped or c
        if gains and min(gains) > 0 and (best is None or min(gains) > min(best[0])):
            best = (gains, capped, text)
    if best:
        rec.update(move=best[2], gains=best[0], capped=best[1], offsets=[b[0] for b in bases])
    rec["secs"] = round(clock() - start, 2)
    return rec


def fresh(sm: dict | None, u: Universe, now: float) -> bool:
    """A search for this board and phase, recent enough to show again (else search again)."""
    return bool(sm) and sm.get("key") == [u.history_base, u.phase] and now - sm["at"] < REUSE_S


SHOWN_KEEP_S = 24 * 3600  # how long a suggestion is remembered (a status comment can stay up for hours)


def remember(offers: dict, sm: dict, now: float) -> dict:
    """A suggested move was just shown to people: keep it in `offers["shown"]` (game data only), for the reply if
    someone plays it and it costs time. Returns what a status comment showing it keeps (engine.outdated_offers)."""
    offer = {"move": sm["move"], "key": list(sm["key"]), "until": sm["gen"] + max(sm.get("offsets") or OFFSETS)}
    offers["shown"] = [o for o in offers.get("shown") or [] if now - o["at"] < SHOWN_KEEP_S and o["move"] != sm["move"]]
    offers["shown"].append({**offer, "at": now})
    return offer


def suggested(offers: dict, command: str, base: int, now: float) -> str | None:
    """Was this move one the bot suggested lately? "board": yes, and another move had changed the board since it was
    tested; "timing": yes, on the board it was tested on; None: no. `base`: the board's history_base as it landed."""
    for o in reversed(offers.get("shown") or []):
        if o["move"] == command and now - o["at"] < SHOWN_KEEP_S:
            return "timing" if o["key"][0] == base else "board"
    return None


def still_helps(u: Universe, forecast: dict | None, move: str, until: int) -> bool:
    """Does `move` still add time on the board as it is now, whenever it lands by generation `until` (the deadline it
    was shown with)? As search measures it, on copies."""
    last = max(OFFSETS[0], until - u.generation)
    cmd = commands.parse("save-move", move, u.grid.shape)
    key, f = [u.history_base, u.phase], forecast or {}
    known = u.phase == ALIVE and f.get("key") == key and "stuck_gen" in f
    stuck = f["stuck_gen"] if known else _stuck(u, CANDIDATE_GENS)
    for off in range(OFFSETS[0], last + 1):
        b = copy.deepcopy(u)
        b.advance_to(u.generation + off)
        if b.phase == DIED:
            return False
        before, _ = _end(stuck, b.generation, CANDIDATE_GENS)
        b.inject([{"command": cmd.desc, "cells": [list(c) for c in cmd.cells]}])
        after, _ = _end(_stuck(b, CANDIDATE_GENS), b.generation, CANDIDATE_GENS)
        if after <= before:
            return False
    return True


def _about(secs: float) -> tuple[float, str]:
    """(number, unit) for 'about N days/hours/minutes'."""
    if secs >= 1.5 * 86400:
        return round(secs / 86400), "days"
    if secs >= 86400 * 0.75:
        return 1, "day"
    if secs >= 1.5 * 3600:
        return round(secs / 3600), "hours"
    if secs >= 3600 * 0.75:
        return 1, "hour"
    return max(1, round(secs / 60)), "minutes"


def amount(gains: list[int], gen_seconds: int, capped: bool) -> str:
    """'about 3 days', 'about 2–3 days', 'about 5 hours to 1 day', 'at least 20 days' (beyond the forecast)."""
    lo, hi = _about(min(gains) * gen_seconds), _about(max(gains) * gen_seconds)
    if capped:  # a lower bound: rounded down
        secs = min(gains) * gen_seconds
        n, unit = (secs // 86400, "day") if secs >= 86400 else (secs // 3600, "hour") if secs >= 3600 else (
            max(1, secs // 60), "minute")
        return f"at least {int(n)} {unit}{'s' * (n != 1)}"
    if lo == hi:
        return f"about {lo[0]} {lo[1]}"
    if lo[1] == hi[1] or (lo[1], hi[1]) in (("day", "days"), ("hour", "hours")):
        return f"about {lo[0]}–{hi[0]} {hi[1]}"
    return f"about {lo[0]} {lo[1]} to {hi[0]} {hi[1]}"


def short_line(sm: dict | None, u: Universe, now: float, gen_seconds: int) -> str | None:
    """line()'s claim in fewer words, for a live-chat answer (200 characters a message): "paste glider 105,63 sw by
    Tue 10:25 PM ET (adds about 2–4 days if nobody else comments first)", or None, as line()."""
    if not sm or not sm.get("move") or not fresh(sm, u, now):
        return None
    until = render.clock(sm["at"] + max(sm.get("offsets") or OFFSETS) * gen_seconds, date=False)
    verb = "breaks the loop and adds" if u.phase == FLATLINING else "adds"
    return f"paste {sm['move']} by {until} ({verb} {amount(sm['gains'], gen_seconds, sm['capped'])} if nobody else comments first)"


def line(sm: dict | None, u: Universe, now: float, launch_time: float, gen_seconds: int) -> str | None:
    """The status comment's line for a tested move, or None (no move added time, or it was tested on
    another board: then the quiet-corner suggestion). It names the last landing time tested as a deadline
    ("if you send it by Tue 7:49 PM ET"), so a status comment that stays up for hours after it was written
    still claims only what was tested, and says where to test a fresh one after that (the live page's move
    lab; the address is the status comment's last line)."""
    if not sm or not sm.get("move") or not fresh(sm, u, now):
        return None
    until = render.clock(sm["at"] + max(sm.get("offsets") or OFFSETS) * gen_seconds, date=False)
    verb = "breaks the loop and adds" if u.phase == FLATLINING else "adds"
    return (f"Want to save it? Comment: {sm['move']} ({verb} {amount(sm['gains'], gen_seconds, sm['capped'])} "
            f"if you send it by {until} and nobody else comments first). After that, test a fresh one on the live page")
