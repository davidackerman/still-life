"""PINNED_ORDER: the deadline, then what to type or paste, then the move log."""
from collections import Counter

import engine
import life
import render
from admission import Comment
from universe import Universe, flatline_gens

LAUNCH = 1_800_000_000.0
NAMES = ("@" + "x" * 39)  # names are cut to 40 characters


def full_text(**kw):
    """The longest status comment there is: 8 named moves, a full leaderboard, a tested move."""
    recent = [render.with_time(f"gen 24,{i:03d} · {NAMES} (live chat): glider 120,70 nw purple black · erased 25 cells "
                               f"· 41d+ → 41d+", LAUNCH, 120) for i in range(8)]
    board = render.leaderboard([(40000, "a"), (30000, "b"), (20000, "c")], [(-40000, "d"), (-30000, "e"), (-1, "f")],
                               {k: NAMES for k in "abcdef"}, 120, "yesterday (Thu, Day 33)")
    paste = ("Want to save it? Comment this to give it more time: glider 120,70 nw (breaks the loop and adds about 22 hours to 1 day if "
             "it lands within the hour and nobody else comments; tested Wed 11:59 PM ET, and it depends on when it lands)")
    return render.pinned_text("FLATLINING · this little world is stuck in a loop: it dies in under 2 hours unless a comment breaks it",
                              recent, "rpent 28,6 orange", main=True, stamp="Wed 11:59 PM ET", board=board,
                              counts=(123_456, 9_999), paste=paste, **kw)


def test_the_deadline_then_what_to_type_then_the_move_log():
    lines = full_text(act_first=True).splitlines()
    assert lines[0] == render.HOOK and lines[1].startswith("FLATLINING") and lines[2].startswith("Want to save it? Comment this to give it more time: ")
    assert "say anything" in lines[3] and "usually reply" in lines[3] and lines[4].startswith("Watch it live")
    assert lines[5] == "" and lines[6].startswith("Latest moves · 123,456 comments so far")
    assert lines.index(render.INTRO_MAIN) > max(i for i, ln in enumerate(lines) if ln.startswith(("•", "Gave it", "Took the")))
    assert lines[-1].startswith("Test a move before you post it, or rewind every move")
    plain = render.pinned_text("ALIVE", [], "rpent 28,6 orange", act_first=True).splitlines()
    assert plain[2] == "Want to join in? Comment: rpent 28,6 orange (a quiet corner right now)"


def test_the_same_lines_only_reordered_and_within_youtubes_limit():
    old, new = full_text(), full_text(act_first=True)
    assert Counter(old.splitlines()) == Counter(new.splitlines()) and len(old) == len(new)
    assert len(new) < render.COMMENT_MAX // 2
    assert old.splitlines()[2] == render.INTRO_MAIN  # off: as before


def test_the_status_comment_follows_the_switch():
    owner = Comment("Ugpin", "UCowner", "2027-01-15T08:00:00Z", "Latest changes to the universe will appear here",
                    by_owner=True)

    class PinYT:
        def __init__(self):
            self.updates = []

        def fetch_comments(self, since, watch=(), now=None):
            return [owner]

        def set_title(self, *a, **k):
            pass

        def set_thumbnail(self, path):
            pass

        def update_comment(self, cid, text, **kw):
            self.updates.append(text)
    for flags, third in ((frozenset(), render.INTRO_MAIN), ({"pinned_order"}, "Want to ")):
        w = engine.World(Universe(life.mask(life.centered("acorn")), flatline_gens()), LAUNCH, key=b"k" * 16)
        yt = PinYT()
        engine.tick(w, LAUNCH + 600, yt, flags=flags)
        assert yt.updates[-1].splitlines()[2].startswith(third)
    assert engine.flags_from_env({"PINNED_ORDER": "on"}) == {"pinned_order"}
