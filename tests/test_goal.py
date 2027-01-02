"""GOAL_2027: 'Can it live to see 2027? N days to go', while it's alive and before 2027."""
import datetime as dt
from zoneinfo import ZoneInfo

import engine
import life
import render
from admission import Comment
from universe import DIED, Universe, flatline_gens

ET = ZoneInfo("America/New_York")


def et(*a):
    return dt.datetime(*a, tzinfo=ET).timestamp()


def test_the_days_to_go_count_by_new_yorks_calendar():
    u = Universe(life.mask(life.centered("acorn")), flatline_gens())
    assert render.goal_line(et(2026, 12, 11, 15, 0), u) == "Can we keep it alive until 2027? 21 days to go!"
    assert render.goal_line(et(2026, 12, 11, 23, 59), u) == "Can we keep it alive until 2027? 21 days to go!"
    assert render.goal_line(et(2026, 12, 31, 0, 1), u) == "Can we keep it alive until 2027? 1 day to go!"
    assert render.goal_line(et(2027, 1, 1, 0, 0), u) is None  # it made it (or not): no more countdown
    u.phase = DIED
    assert render.goal_line(et(2026, 12, 11, 15, 0), u) is None


class PinYT:
    def __init__(self, comments):
        self.comments, self.updates = comments, []

    def fetch_comments(self, since, watch=(), now=None):
        return self.comments

    def set_title(self, *a, **k):
        pass

    def set_thumbnail(self, path):
        pass

    def update_comment(self, cid, text, **kw):
        self.updates.append(text)


def test_the_status_comments_carry_it_under_the_status_and_the_live_page_is_told():
    launch = et(2026, 12, 10, 12, 0)
    owner = Comment("Ugpin", "UCowner", "2026-12-10T17:00:00Z", "Latest changes to the universe will appear here",
                    by_owner=True)
    w = engine.World(Universe(life.mask(life.centered("acorn")), flatline_gens()), launch, key=b"k" * 16)
    yt = PinYT([owner])
    engine.tick(w, launch + 600, yt, flags={"goal_2027"})
    lines = yt.updates[-1].splitlines()
    assert lines[0] == render.HOOK and lines[1].startswith("ALIVE") and lines[2] == "Can we keep it alive until 2027? 22 days to go!"
    assert w.to_state()[0]["display"]["goal_2027"] is True  # docs/index.html shows it only then
    for t in range(1200, 86400, 1800):
        engine.tick(w, launch + t, yt, flags={"goal_2027"})
    engine.tick(w, launch + 86400, yt, flags={"goal_2027"})  # the next day: the count is part of what it says
    assert yt.updates[-1].splitlines()[2] == "Can we keep it alive until 2027? 21 days to go!"
    w2, yt2 = engine.World(Universe(life.mask(life.centered("acorn")), flatline_gens()), launch, key=b"k" * 16), PinYT([owner])
    engine.tick(w2, launch + 600, yt2)  # off by default
    assert "2027" not in yt2.updates[-1] and "goal_2027" not in w2.to_state()[0]["display"]
    assert engine.flags_from_env({"GOAL_2027": "on"}) == {"goal_2027"}


def test_the_live_page_shows_it_only_when_the_bot_says_so():
    html = open("docs/index.html", encoding="utf-8").read()
    assert '<p id="goal" class="goal" hidden></p>' in html and "(d.display || {}).goal_2027" in html
    assert 'S.goal && S.phase !== "DIED" && days > 0' in html and "Can it live to see 2027?" in html
