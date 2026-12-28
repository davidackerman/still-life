"""The tested move to paste (savemove.py)."""
import copy

import commands
import engine
import life
import render
import savemove
from admission import Comment
from universe import ALIVE, FLATLINING, Universe, flatline_gens

LAUNCH = 1_800_000_000.0


def acorn():
    return Universe(life.mask(life.centered("acorn")), flatline_gens())


def test_every_candidate_is_typed_exactly_as_the_board_reads_it():
    u = acorn()
    cands = savemove.candidates(u.grid, 7)
    assert 20 <= len(cands) <= savemove.CANDIDATES and len(set(cands)) == len(cands)
    assert {c.split()[0] for c in cands} == {"glider", "acorn", "rpent"}
    for text in cands:
        assert commands.parse("anyone", text).desc == text  # pasting it lands exactly what was tested
    assert savemove.candidates(u.grid, 7) == cands  # the same board, the same candidates


def test_the_pick_adds_time_at_every_landing_time_tested_as_a_real_comment_would():
    u = acorn()
    u.advance_to(300)
    f = {"key": [u.history_base, u.phase], "stuck_gen": u.forecast_stuck(30000)}
    rec = savemove.search(u, f, LAUNCH, horizon=4000)
    assert rec["move"] and len(rec["gains"]) == len(savemove.OFFSETS) and min(rec["gains"]) > 0
    cmd = commands.parse("x", rec["move"])
    for off, gain in zip(rec["offsets"], rec["gains"]):  # the same measure as a comment's effect
        b = copy.deepcopy(u)
        b.advance_to(u.generation + off)
        [eff] = engine.comment_effects(b, [{"command": cmd.desc, "cells": [list(c) for c in cmd.cells]}])
        assert engine.effect_gens({**eff, "horizon": 4000}) == gain or rec["capped"]
    assert u.generation == 300 and u.phase == ALIVE  # (worked on copies)


def test_a_search_stops_at_its_time_budget():
    ticks = iter(range(10_000))
    rec = savemove.search(acorn(), None, LAUNCH, budget_s=5, horizon=500, clock=lambda: next(ticks))
    assert 0 < rec["tried"] < savemove.CANDIDATES  # cut short; it used what it had


def test_no_move_that_adds_time_means_the_quiet_corner_suggestion(monkeypatch):
    cells = life.place(life.PATTERNS["block"], 0, 0) + life.place(life.PATTERNS["blinker"], 60, 30)
    u = Universe(life.mask(cells), flatline_gens())
    monkeypatch.setattr(savemove, "candidates", lambda grid, seed, n=0: ["block 0,0"])  # already there
    rec = savemove.search(u, None, LAUNCH, horizon=500)
    assert rec["move"] is None and savemove.line(rec, u, LAUNCH, LAUNCH, 120) is None
    text = render.pinned_text("status", [], "rpent 28,6 orange", paste=savemove.line(rec, u, LAUNCH, LAUNCH, 120))
    assert "Comment: rpent 28,6 orange (a quiet corner right now)" in text and "Want to save it" not in text


def test_the_line_says_how_much_when_it_was_tested_and_that_it_depends():
    u = acorn()
    rec = {"key": [u.history_base, u.phase], "at": LAUNCH, "gen": 0, "move": "glider 88,12 se",
           "gains": [2100, 2200, 2400], "capped": False, "offsets": [2, 15, 30]}
    line = savemove.line(rec, u, LAUNCH + 60, LAUNCH, 120)
    assert line == ("Want to save it? Comment: glider 88,12 se (adds about 3 days if you send it by Fri 4:00 AM ET "
                    "and nobody else comments first). After that, test a fresh one on the live page")
    assert savemove.amount([700, 2200], 120, False) == "about 1–3 days"
    assert savemove.amount([100, 200], 120, False) == "about 3–7 hours"
    assert savemove.amount([200, 900], 120, False) == "about 7 hours to 1 day"
    assert savemove.amount([9000, 9100], 120, True) == "at least 12 days"  # beyond the forecast: rounded down
    assert savemove.amount([1447, 1475], 120, True) == "at least 2 days"
    u.advance_to(10)
    assert savemove.line(rec, u, LAUNCH + 60, LAUNCH, 120) is not None  # the same board, a few minutes on
    u.inject([{"cells": [[5, 5], [6, 5], [5, 6], [6, 6]]}])
    assert savemove.line(rec, u, LAUNCH + 60, LAUNCH, 120) is None  # another board: not shown


def test_a_search_is_reused_on_the_same_board_for_a_while():
    u = acorn()
    rec = {"key": [u.history_base, u.phase], "at": LAUNCH}
    assert savemove.fresh(rec, u, LAUNCH + savemove.REUSE_S - 1)
    assert not savemove.fresh(rec, u, LAUNCH + savemove.REUSE_S)
    assert not savemove.fresh(None, u, LAUNCH)


class PinYT:
    def __init__(self, comments=()):
        self.comments, self.updates = list(comments), []

    def fetch_comments(self, since, watch=(), now=None):
        return self.comments

    def set_title(self, t, grid_text="", **kw):
        pass

    def set_thumbnail(self, path):
        pass

    def update_comment(self, cid, text, **kw):
        self.updates.append((cid, text))


def owner_status():
    return Comment("Ugpin", "UCowner", "2027-01-15T08:00:00Z", "Latest changes to the universe will appear here",
                   by_owner=True)


def test_the_status_comment_suggests_the_tested_move_and_searches_only_when_writing(monkeypatch):
    monkeypatch.setattr(savemove, "CANDIDATE_GENS", 3000)
    calls = []
    real = savemove.search
    monkeypatch.setattr(savemove, "search", lambda *a, **k: calls.append(1) or real(*a, **k))
    u = acorn()
    u.advance_to(300)  # (at gen 5 nothing tried adds time at every landing time: the quiet corner, then)
    w, t0 = engine.World(u, LAUNCH, key=b"k" * 16), LAUNCH + 300 * 120
    yt = PinYT([owner_status()])
    engine.tick(w, t0 + 60, yt, flags={"save_move"})
    text = yt.updates[-1][1]
    assert len(calls) == 1 and w.save_move["move"]
    assert f"👉 Want to save it? Comment: {w.save_move['move']} (adds " in text
    assert "and nobody else comments first)" in text and "test a fresh one on the live page" in text
    assert "Want to join in?" not in text and text.rstrip().splitlines()[-1].startswith("Test a move before you post it, or rewind every move")
    for t in range(360, 3000, 300):  # nothing to write: no search
        engine.tick(w, t0 + t, yt, flags={"save_move"})
    assert len(calls) == 1 and len(yt.updates) == 1
    back = engine.World.from_state(*w.to_state(), w.key)
    assert back.save_move == w.save_move  # kept (game data only)
    w2, yt2 = engine.World(acorn(), LAUNCH, key=b"k" * 16), PinYT([owner_status()])
    engine.tick(w2, LAUNCH + 600, yt2)  # off by default
    assert "Want to join in?" in yt2.updates[-1][1] and "Want to save it" not in yt2.updates[-1][1] and w2.save_move is None


def test_in_a_countdown_it_says_it_breaks_the_loop():
    u = acorn()
    u.advance_to(1900)
    assert u.phase == FLATLINING
    rec = savemove.search(u, None, LAUNCH, horizon=3000)
    assert rec["move"] and "breaks the loop and adds" in savemove.line(rec, u, LAUNCH, LAUNCH, 120)


def test_a_new_shorts_first_status_comment_has_it_too(monkeypatch):
    import daily
    monkeypatch.setattr(savemove, "CANDIDATE_GENS", 3000)
    u = acorn()
    u.advance_to(300)
    w = engine.World(u, LAUNCH, key=b"k" * 16, pinned_suggest=render.suggestion(u))
    engine.refresh_forecast(w)
    monkeypatch.setenv("SAVE_MOVE", "on")
    assert "👉 Want to save it? Comment: " in daily.first_status(w, LAUNCH + 300 * 120)
    monkeypatch.delenv("SAVE_MOVE")
    w.save_move = None
    assert "Want to join in? Comment: " in daily.first_status(w, LAUNCH + 300 * 120)
