"""LOOP_ALARM: when it gets stuck in a loop, say so at once, everywhere people look."""
import json

import pytest

import engine
import life
import render
import youtube
from admission import Comment
from universe import CONTESTED, FLATLINING, Universe, flatline_gens

LAUNCH = 1_800_000_000.0
STUCK_AT = 1855 * 120  # the acorn gets stuck in a loop at gen 1,855 (61.8 h)
ON = {"loop_alarm"}


def world(shorts=7):
    w = engine.World(Universe(life.mask(life.centered("acorn")), flatline_gens()), LAUNCH, key=b"k" * 16)
    w.pinned = {str(v): {"id": f"P{v}"} for v in range(shorts + 1)}  # the main video's and 7 Shorts'
    return w


class AlarmYT:
    """Everything the alarm writes, recorded. `over`: the day's writes are past the write limit, so a
    write goes through only if allowed to dip into the reads' reserve (as youtube.Quota would)."""

    def __init__(self, comments=(), over=False, live=True):
        self.comments, self.over, self.live = list(comments), over, live
        self.titles, self.updates, self.messages, self.stream_titles = [], [], [], []

    def _spend(self, headroom):
        if self.over and headroom > -engine.ALARM_DIP:
            raise youtube.QuotaExceeded("over the write limit")

    def fetch_comments(self, since, watch=(), now=None):
        return self.comments

    def set_title(self, t, grid_text="", headroom=0):
        self._spend(headroom)
        self.titles.append(t)

    def set_thumbnail(self, path):
        pass

    def view_counts(self):
        return {str(v): 100 for v in range(8)}  # nobody watching: no rewrites but the alarm's

    def update_comment(self, cid, text, headroom=0):
        self._spend(headroom)
        self.updates.append((cid, text))

    def insert_chat_message(self, text, headroom=0):
        self._spend(headroom)
        if not self.live:
            return None
        self.messages.append(text)
        return f"M{len(self.messages)}"

    def set_stream_title(self, title, critical=False, headroom=0):
        self._spend(headroom)
        if not self.live:
            return None
        self.stream_titles.append(title)
        return "B1"


def run(w, yt, start, end, step=300, flags=ON):
    out = []
    for t in range(start, end, step):
        out.append((t, engine.tick(w, LAUNCH + t, yt, flags=flags)))
    return out


def test_the_title_says_it_is_stuck_on_the_run_it_gets_stuck_even_without_the_alarm():
    w, yt = world(), AlarmYT()
    run(w, yt, STUCK_AT - 3000, STUCK_AT + 600, flags=frozenset())
    assert w.universe.phase == FLATLINING
    assert yt.titles[-1] == "This video dies in 1d 00h 00m: its universe is stuck in a loop · live title"
    assert w.last_title_at <= LAUNCH + STUCK_AT + 300  # the first run after it got stuck
    assert yt.messages == [] and yt.stream_titles == []  # (the alarm is off)


def test_the_alarm_fires_once_rewriting_the_newest_status_comments_and_telling_the_chat():
    w, yt = world(), AlarmYT()
    run(w, yt, STUCK_AT - 3000, STUCK_AT - 300)
    before = len(yt.updates)
    [(t, ev)] = run(w, yt, STUCK_AT, STUCK_AT + 300)
    assert w.universe.phase == FLATLINING
    assert any(e["type"] == "display" and e["what"] == "loop_alarm" for e in ev)
    rewritten = [cid for cid, _ in yt.updates[before:]]
    assert rewritten == ["P0", "P3", "P4", "P5", "P6", "P7"]  # the main video's and the newest 5 Shorts', at once
    assert all(text.startswith(f"{render.HOOK}\nFLATLINING") for _, text in yt.updates[before:])
    when = render.when_at(LAUNCH, w.universe.deadline_gen, 120, w.universe.generation)
    assert yt.messages == [f"STUCK in a loop: it dies {when} unless someone types a move. Type anything to break it."]
    assert when.endswith(" ET") and len(yt.messages[0]) <= youtube.CHAT_MESSAGE_MAX
    assert yt.stream_titles == [f"STUCK IN A LOOP · dies {when} unless someone types · Game of Life 24/7"]
    assert len(yt.stream_titles[0]) <= youtube.TITLE_MAX_CHARS
    assert "stuck in a loop" in yt.titles[-1]
    w = engine.World.from_state(*w.to_state(), w.key)  # (kept across runs)
    n = len(yt.updates)
    run(w, yt, STUCK_AT + 300, STUCK_AT + 4 * 3600)
    assert len(yt.messages) == 1 and len(yt.stream_titles) == 1  # once per loop
    assert len([cid for cid, _ in yt.updates[n:] if cid != "P0"]) == 0  # the Shorts: back to their own pace
    assert w.alarm["deadline"] == w.universe.deadline_gen and w.alarm["pinned"] == []


def test_the_alarm_goes_through_when_the_days_writes_are_used_up():
    w, yt = world(), AlarmYT()
    run(w, yt, STUCK_AT - 3000, STUCK_AT - 300)
    yt.over = True
    before = len(yt.updates)
    [(t, ev)] = run(w, yt, STUCK_AT, STUCK_AT + 300)
    assert "stuck in a loop" in yt.titles[-1] and len(yt.messages) == 1 and len(yt.stream_titles) == 1
    assert len(yt.updates) - before == 1 + engine.ALARM_SHORTS
    run(w, yt, STUCK_AT + 300, STUCK_AT + 3 * 3600)
    assert len(yt.updates) - before == 1 + engine.ALARM_SHORTS  # past the alarm, writes give way as before


def test_when_the_loop_breaks_the_stream_gets_its_usual_title_back():
    w, yt = world(), AlarmYT()
    run(w, yt, STUCK_AT - 600, STUCK_AT + 1200)
    assert w.alarm["stream"] == "set"
    # posted at 62.5 h = gen 1,875, where this glider breaks the loop for good (test_engine's save)
    yt.comments.append(Comment("save", "UCsaver", "2027-01-17T22:30:00Z", "glider 4,20 ne"))
    run(w, yt, 225000, 225600)
    assert w.universe.phase == CONTESTED and w.alarm["stream"] == "restored"
    assert yt.stream_titles[-1].startswith("A living world you can touch")


def test_no_live_chat_or_stream_means_nothing_to_tell_them():
    w, yt = world(), AlarmYT(live=False)
    run(w, yt, STUCK_AT - 600, STUCK_AT + 1200)
    assert yt.messages == [] and w.alarm["chat"] is False and w.alarm["stream"] == "none"


def test_off_by_default():
    assert engine.flags_from_env({"LOOP_ALARM": "on"}) == {"loop_alarm"}
    w, yt = world(), AlarmYT()
    run(w, yt, STUCK_AT - 600, STUCK_AT + 1200, flags=frozenset())
    assert w.alarm is None and "alarm" not in json.dumps(w.to_state()[0]["display"])


def test_the_days_stream_retitle_keeps_the_alarms_title_while_it_is_stuck():
    import daily

    class Store:
        def save(self, world, events):
            pass
    w, yt = world(), AlarmYT()
    w.universe.advance_to(1900)
    w.alarm = {"deadline": w.universe.deadline_gen, "stream": "set"}
    daily._go_live(w, Store(), yt, LAUNCH + 1900 * 120, "SHORT9", {"date": "2027-01-17", "slot": 20, "day": 3},
                   "Day 3", "countdown", evening=False)
    assert yt.stream_titles == [engine.alarm_texts(w)[1]]
    w.alarm["stream"] = "restored"
    daily._go_live(w, Store(), yt, LAUNCH + 1900 * 120, "SHORT9", {"date": "2027-01-17", "slot": 20, "day": 3},
                   "Day 3", "countdown", evening=False)
    assert yt.stream_titles[-1].startswith("A living world you can touch")
