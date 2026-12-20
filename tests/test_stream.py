"""stream.py: loads the committed state, keeps time like the tick, draws, and
never lets the stream key into its messages."""
import datetime as dt
import os
import shutil

import numpy as np
import pytest

import stream
import tick
from admission import Comment

KEY = b"test-state-key-0123456789"
LAUNCH = 1_800_000_000.0


class FakeYT:
    def __init__(self, comments):
        self.comments = comments

    def fetch_comments(self, since, watch=(), now=None):
        return [c for c in self.comments if c.published_at <= iso(now)] if now else list(self.comments)

    def set_title(self, t, grid_text=""):
        pass

    def set_thumbnail(self, path):
        pass


def iso(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def state_dir(tmp_path, monkeypatch):
    for k in ("SEED", "GEN_SECONDS", "FLATLINE_HOURS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LAUNCH_TIME", str(int(LAUNCH)))
    yt = FakeYT([Comment("c1", "u1", iso(LAUNCH + 900), "glider 64,71 nw"),
                 Comment("c2", "u2", iso(LAUNCH + 2500), "hello")])
    for t in range(0, 3600, 600):
        tick.run(str(tmp_path), LAUNCH + t, lambda w: yt, KEY, thumb_path=None)
    return str(tmp_path)


def test_load_steps_to_the_wall_clock_and_finds_new_moves(state_dir):
    first = stream.load(state_dir, now=LAUNCH + 3000)
    assert first.u.generation == 25 and first.video == stream.MAIN_VIDEO and first.universe_no == 1
    assert first.new == []  # only moves after `after_seq` are new
    later = stream.load(state_dir, after_seq=0, now=LAUNCH + 3600 + 250)
    assert later.u.generation == 32  # the last tick stopped at gen 25; the clock says 32
    assert [e["command"].split()[0] for e in later.new] == ["glider", "random"]
    assert all(e["cells"] for e in later.new)
    assert stream.load(state_dir, after_seq=later.seq, now=LAUNCH + 3600).new == []


def test_a_frame_is_full_size_and_shows_a_ripple(state_dir):
    snap = stream.load(state_dir, now=LAUNCH + 3700)
    screen = stream.Screen(snap)
    newer = stream.load(state_dir, after_seq=0, now=LAUNCH + 3700)
    screen.swap(newer, LAUNCH + 3700)
    assert len(screen.tags) == len(newer.new) >= 1
    assert screen.animating(LAUNCH + 3701) and not screen.animating(LAUNCH + 3700 + stream.RIPPLE_S + 1)
    im = screen.compose(LAUNCH + 3701)
    assert im.size == (stream.SW, stream.SH)
    # the clock moves the board on by itself
    gen = screen.snap.u.generation
    screen.tick(LAUNCH + 3700 + 2 * 120)
    assert screen.snap.u.generation == gen + 2


def test_centre_px_handles_the_wrap():
    # a glider straddling the right edge is centred near that edge, not mid-board
    cx, _ = stream.centre_px([(127, 5), (0, 5), (1, 6)], (72, 128))
    cell, left, _ = stream.geometry((72, 128))
    assert abs(cx - (left + 128 * cell)) < 2 * cell or abs(cx - left) < 2 * cell


def test_effect_colors():
    assert stream.effect_color("2d 23h → 8d 22h") == stream.PHASE_COLOR["ALIVE"]
    assert stream.effect_color("8d 21h → 2d 23h") == (240, 90, 90)
    assert stream.effect_color("still 3d 0h") == stream.MUTED
    assert stream.effect_color("3d 0h → 42d+") == stream.PHASE_COLOR["ALIVE"]


def test_the_stream_key_is_never_logged():
    assert stream.redact("rtmps://a.rtmps.youtube.com/live2/abcd-1234: I/O error", "abcd-1234") == \
        "rtmps://a.rtmps.youtube.com/live2/[stream key]: I/O error"
    cmd = stream.ffmpeg_cmd(stream.INGEST + "abcd-1234", 5500)
    assert cmd[-1].endswith("abcd-1234") and "-f" in cmd and "flv" in cmd


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_streams_to_a_file(state_dir, tmp_path):
    import os
    repo = tmp_path / "repo"
    shutil.copytree(state_dir, repo / "state")
    out = str(tmp_path / "s.flv")
    assert stream.stream(str(repo), out, None, 1.0, False, 2000) == 0
    assert os.path.getsize(out) > 10_000


def test_it_says_when_comments_were_last_checked(state_dir):
    snap = stream.load(state_dir, now=LAUNCH + 3700)
    assert snap.checked == LAUNCH + 3000  # the last tick ran at +3000
    assert stream.checked_text(snap.checked, LAUNCH + 3030) == "chat checked just now"
    assert stream.checked_text(snap.checked, LAUNCH + 3000 + 4 * 60 + 5) == "chat checked 4 min ago"
    assert stream.checked_text(None, LAUNCH) == ""


def test_the_soundtrack_follows_the_board():
    import numpy as np
    import stream_audio as sa
    s, same = sa.Soundtrack(), sa.Soundtrack()  # the music never stops: compare with the same music, no births
    for x in (s, same):
        x.set_phase("ALIVE")
    n = sa.SR // 10
    quiet = np.frombuffer(b"".join(s.chunk(n) for _ in range(10)), "<i2")  # a second: the music only
    for _ in range(10):
        same.chunk(n)
    assert len(quiet) == 2 * n * 10 and np.abs(quiet).max() < 32767
    before = np.zeros((72, 128), np.uint8)
    after = before.copy()
    after[10:14, 20:24] = 1  # 16 cells born
    s.generation(before, after)
    loud = np.frombuffer(b"".join(s.chunk(n) for _ in range(10)), "<i2").astype(float)
    base = np.frombuffer(b"".join(same.chunk(n) for _ in range(10)), "<i2").astype(float)
    assert np.sqrt(((loud - base) ** 2).mean()) > 0.3 * np.sqrt((base ** 2).mean())  # the births are clearly heard
    s2 = sa.Soundtrack()
    s2.set_phase("ALIVE")
    s2.generation(before, after, steps=sa.MAX_STEP + 1)  # a jump, not a generation: no notes
    assert not s2.buf.any()
    for _ in range(20):
        s2.landed(5, 128)  # a burst of comments: chimes, but not piled up for ever
    assert s2.last_chime - s2.t <= 3 * sa.SR


def test_streams_with_sound_to_a_file(state_dir, tmp_path):
    import subprocess
    repo = tmp_path / "repo"
    shutil.copytree(state_dir, repo / "state")
    out = tmp_path / "s.mp4"
    assert stream.stream(str(repo), str(out), None, 2.0, False, 800, sound=True) == 0
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,sample_rate",
                            "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout
    assert "audio,48000" in probe and "video" in probe


def test_rewinds_run_every_cycle():
    at = LAUNCH + 5 * stream.REWIND_EVERY_S  # LAUNCH is on the hour
    assert stream.rewind_slot(at + 5) == at
    assert stream.rewind_slot(at + stream.REWIND_S + 1) is None


def test_the_rewind_ends_on_the_live_board(state_dir):
    import numpy as np
    snap = stream.load(state_dir, now=LAUNCH + 3700)
    r = stream.Rewind(state_dir, 0.0, snap.u.generation)
    r.advance(stream.REWIND_S / 2)
    assert 0 < r.u.generation < snap.u.generation
    r.advance(stream.REWIND_S)
    assert r.u.generation == snap.u.generation and np.array_equal(r.u.grid, snap.u.grid)
    assert r.done(stream.REWIND_S)


def test_the_screen_rewinds_then_goes_live_again(state_dir):
    import stream_audio
    now = LAUNCH + 3600 + 10  # 10 s into the rewind that began on the hour
    screen = stream.Screen(stream.load(state_dir, now=now))
    screen.sound = stream_audio.Soundtrack()
    screen.tick(now, state_dir)
    assert screen.rewind is not None and screen.animating(now)
    assert screen.compose(now).size == (stream.SW, stream.SH)
    screen.tick(now + stream.REWIND_S, state_dir)
    assert screen.rewind is None  # live again
    screen.tick(now + stream.REWIND_S + 1, state_dir)
    assert screen.rewind is None  # one rewind per slot


def test_a_checkout_whose_state_wont_load_is_reset_to_github_and_streams(state_dir, tmp_path):
    """2026-12-14: a cut-short pull left history.bin ahead of state.json; every restart then failed loading it, for
    hours, before the puller could fetch a fix. Now the start resets the checkout to GitHub's latest and goes on."""
    import subprocess

    def git(*a, cwd):
        return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=cwd, check=True,
                              capture_output=True, text=True).stdout
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    git("init", "-q", "--bare", "-b", "main", str(origin), cwd=tmp_path)
    git("clone", "-q", str(origin), str(work), cwd=tmp_path)
    shutil.copytree(state_dir, work / "state", ignore=shutil.ignore_patterns("origin.git", "work"))
    git("add", "-A", cwd=work)
    git("commit", "-qm", "state", cwd=work)
    git("push", "-q", "origin", "HEAD:main", cwd=work)
    good = stream.load(str(work / "state")).u.generation
    with open(work / "state" / "history.bin", "ab") as f:  # the half-pulled checkout: history.bin runs ahead
        f.write(bytes(32) * 5)
    (work / ".git" / "index.lock").write_text("")
    os.utime(work / ".git" / "index.lock", (0, 0))  # (left by a git killed long ago)
    with pytest.raises(ValueError, match="runs past"):
        stream.load(str(work / "state"))
    with pytest.raises(ValueError):  # without pulls (a local preview) it leaves git alone
        stream.load_or_repair(str(work), str(work / "state"), pull=False)
    snap = stream.load_or_repair(str(work), str(work / "state"), pull=True, wait_s=0)
    assert snap.u.generation == good
    assert git("status", "--porcelain", "--untracked-files=no", cwd=work) == ""
    assert not (work / ".git" / "index.lock").exists()


def test_the_puller_only_pulls_when_github_has_a_new_commit(tmp_path):
    import subprocess

    def git(*a, cwd=tmp_path):
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=cwd, check=True,
                       capture_output=True)

    def commit(repo, text):
        (repo / "f").write_text(text)
        git("add", "f", cwd=repo)
        git("commit", "-qm", text, cwd=repo)
        git("push", "-q", "origin", "main", cwd=repo)
    git("init", "-q", "--bare", "-b", "main", "origin")
    for name in ("work", "other"):
        git("init", "-q", "-b", "main", name)
        git("remote", "add", "origin", str(tmp_path / "origin"), cwd=tmp_path / name)
    commit(tmp_path / "work", "1")
    p = stream.Puller(str(tmp_path / "work"), str(tmp_path / "work"), 0, pull=False)
    assert p._unchanged()
    git("pull", "-q", "origin", "main", cwd=tmp_path / "other")
    commit(tmp_path / "other", "2")
    assert not p._unchanged()
    assert not stream.Puller(str(tmp_path / "nowhere"), str(tmp_path), 0, pull=False)._unchanged()  # can't tell: pull


def test_labels_never_hunt_for_a_free_row_for_ever(state_dir):
    """Ten moves at once near the bottom edge (03:24 UTC, Nov 11) froze the stream:
    the old loop sent a label back and forth between two blocked rows."""
    import signal
    assert stream.free_row(500, 0, 100, [(0, 100, 500), (0, 100, 534), (0, 100, 466)], 0, 520) == 432
    assert stream.free_row(500, 0, 100, [(0, 100, y) for y in range(0, 1000, 10)], 0, 520) == 500  # none free
    now = LAUNCH + 3700
    screen = stream.Screen(stream.load(state_dir, now=now))
    h, w = screen.snap.u.grid.shape
    screen.tags = [stream.Tag(f"random 5x5 at {x},{y}", [(x, y)], now)  # same column, 2 rows apart, at the bottom
                   for x, y in [(6, 17), (64, h - 3), (64, h - 1), (90, h - 1)]]
    signal.signal(signal.SIGALRM, lambda *_: pytest.fail("a frame took over 5 s"))
    signal.alarm(5)
    try:
        assert screen.compose(now + 1).size == (stream.SW, stream.SH)
    finally:
        signal.alarm(0)


def test_a_frame_that_never_comes_ends_the_process(state_dir, tmp_path, monkeypatch):
    """No frame for STALL_S: exit, so systemd starts it again (YouTube ends a broadcast that gets nothing)."""
    import os
    import threading
    repo = tmp_path / "repo"
    shutil.copytree(state_dir, repo / "state")
    exits, exited = [], threading.Event()
    monkeypatch.setattr(stream, "STALL_S", 0.4)
    monkeypatch.setattr(os, "_exit", lambda code: (exits.append(code), exited.set()))
    real, calls = stream.Screen.compose, []

    def stuck(self, now):
        calls.append(now)
        if len(calls) > 1:  # the second frame never finishes
            exited.wait(10)
            raise BrokenPipeError
        return real(self, now)
    monkeypatch.setattr(stream.Screen, "compose", stuck)
    assert stream.stream(str(repo), str(tmp_path / "s.flv"), None, 30.0, False, 800, sound=False) == 1
    assert exits == [1]


def test_the_countdown_ticks_to_the_death_date_and_the_curve_jumps_at_moves(state_dir):
    assert stream.clock(3 * 86400 + 3723) == "3d 01:02:03" and stream.clock(59) == "00:00:59" and stream.clock(-5) == "00:00:00"
    now = LAUNCH + 3700
    snap = stream.load(state_dir, now=now)
    die = stream.death_gen(snap)
    assert snap.u.phase == "ALIVE" and die is not None
    left = int(snap.launch + die * snap.gen_seconds - now)
    assert stream.countdown_text(snap, now) == "in " + stream.clock(left)
    assert stream.countdown_text(snap, now + 1) == "in " + stream.clock(left - 1)  # it ticks
    # the curve: from launch to now, falling a generation per generation, jumping at the moves
    pts, jumps = stream.time_left_curve(snap)
    assert pts[0][0] == 0 and pts[-1] == (snap.u.generation, die - snap.u.generation)
    assert all(a[0] <= b[0] for a, b in zip(pts, pts[1:]))
    dies = [d for _, d in snap.deaths] + [die]
    assert snap.deaths and len(jumps) == sum(a != b for a, b in zip(dies, dies[1:]))  # one per move that changed it
    for (g0, v0), (g1, v1) in zip(pts, pts[1:]):
        if g1 > g0:
            assert v0 - v1 == g1 - g0  # between moves it just runs down
    snap.deaths = []  # no moves yet: a straight line
    assert stream.time_left_curve(snap)[1] == []


def test_the_bed_drifts_through_its_chords_and_darkens_when_stuck():
    import numpy as np
    import stream_audio as sa
    s = sa.Soundtrack()
    s.set_phase("ALIVE")
    chords = [s.chord(int(i * sa.CHORD_S * sa.SR)) for i in range(len(sa.PROGRESSION) + 1)]
    assert chords[:-1] == sa.PROGRESSION and chords[-1] == sa.PROGRESSION[0]  # and round again
    n = sa.SR // 10
    for _ in range(300):
        s.chunk(n)
    root, notes = sa.PROGRESSION[0]
    assert s.bed[("root", root)] > 0.9 and all(s.bed[("note", f)] > 0.9 for f in notes)
    s.set_phase("FLATLINING")
    for _ in range(40):  # four seconds: it has moved to the stuck chord
        s.chunk(n)
    root, notes = sa.HOLD["FLATLINING"]
    assert all(s.bed[("note", f)] > 0.9 for f in notes)
    assert all(g < 0.1 for (kind, f), g in s.bed.items() if kind == "note" and f not in notes)
    s.set_phase("DIED")
    for _ in range(60):
        s.chunk(n)
    assert all(g < 0.01 for g in s.bed.values())
    assert np.abs(np.frombuffer(s.chunk(n), "<i2")).max() < 32767 * 10 ** (-45 / 20)  # silent (< -45 dBFS) once it died


def test_new_moves_replay_from_where_they_landed_then_go_live(state_dir):
    import numpy as np
    now = LAUNCH + 3700
    old = stream.load(state_dir, now=now)
    screen = stream.Screen(old)
    screen.zoom = False  # on the whole board (the tall stream's; in 3D they play up close: see below)
    new = stream.load(state_dir, after_seq=0, now=now)  # both comments' moves are new
    screen.swap(new, now, state_dir)
    r = screen.replay
    assert r is not None and screen.snap is old  # the panel waits for the replay
    assert r.first == min(e["gen"] for e in new.new) and r.u.generation == r.first and not screen.tags
    assert r.end - r.start <= stream.REPLAY_MAX_S + 1e-6  # a long gap plays faster
    screen.tick(now + stream.REPLAY_HOLD_S + 0.01)
    assert len(screen.tags) == 1 and screen.animating(now + 2)  # the first one has landed
    assert screen.compose(now + 2).size == (stream.SW, stream.SH)  # with its banner
    t = now
    while screen.replay and t < now + 30:
        t += 0.1
        screen.tick(t)
    assert screen.replay is None and screen.snap is new and len(screen.tags) == len(new.new)
    assert np.array_equal(r.u.grid, new.u.grid)  # it ends on the live board
    # an update in the middle of a replay finishes it first
    screen = stream.Screen(old)
    screen.zoom = False
    screen.swap(new, now, state_dir)
    screen.swap(stream.load(state_dir, after_seq=new.seq, now=now), now + 1, state_dir)
    assert screen.replay is None and len(screen.tags) == len(new.new)


def test_latest_moves_say_how_long_ago_they_came_in(state_dir):
    assert stream.ago(30) == "just now" and stream.ago(12 * 60 + 5) == "12 min ago"
    assert stream.ago(2 * 3600 + 300) == "2h 05m ago" and stream.ago(5 * 3600 + 900) == "5h ago"
    assert stream.ago(86400 + 3 * 3600) == "1d 3h ago" and stream.ago(-5) == "just now"
    snap = stream.load(state_dir, now=LAUNCH + 3700)
    # an effect long enough to push the age onto its own line, and a line with no generation
    snap.recent = ["gen 7: glider 64,71 nw · 2d 17h → 2d 22h", "gen 20: random 5x5 at 1,2 · " + "very " * 30,
                   "a line with no generation"] + snap.recent
    assert stream.Screen(snap).compose(LAUNCH + 3700).size == (stream.SW, stream.SH)


def test_the_rewind_is_counted_down_and_the_graph_and_labels_follow_the_past(state_dir):
    slot = LAUNCH // stream.REWIND_EVERY_S * stream.REWIND_EVERY_S + stream.REWIND_EVERY_S
    assert stream.rewind_text(slot + 10) == "rewinding: the story so far"
    left = stream.REWIND_EVERY_S - 100
    assert stream.rewind_text(slot + 100) == f"next rewind in {left // 60}:{left % 60:02d}"
    assert stream.rewind_text(slot - 61) == "next rewind in 1:01"
    pts = [(0, 100), (50, 50), (50, 80), (100, 30)]  # a fall, a jump at 50, a fall
    assert stream.curve_until(pts, 25) == [(0, 100), (25, 75.0)]
    assert stream.curve_until(pts, 50) == [(0, 100), (50, 50), (50, 80)]  # the jump has happened
    assert stream.curve_until(pts, 75) == [(0, 100), (50, 50), (50, 80), (75, 55.0)]
    assert stream.curve_until(pts, 200) == pts
    assert stream.curve_from(pts, 75) == [(75, 55.0), (100, 30)]
    lo, hi, mean = stream.typical(pts, 0, 100, 2)[1]  # 50 to 100: the jump to 80, then down to 30
    assert (lo, hi) == (30, 80) and 50 < mean < 60
    snap = stream.load(state_dir, now=LAUNCH + 3700)
    screen = stream.Screen(snap)
    screen.rewind = r = stream.Rewind(state_dir, slot, snap.u.generation)
    assert set(r.big) <= set(r.h.effects) and len(r.big) <= stream.REWIND_TAGS
    seen, t = [], slot
    while not r.done(t):
        r.advance(t)
        seen += [tg.text for tg in r.tags if tg.text not in seen]
        assert all(t - tg.t0 < stream.REWIND_TAG_S for tg in r.tags)  # each label goes after a few seconds
        if r.tags:
            assert screen.compose(t).size == (stream.SW, stream.SH)  # the graph drawn every frame
        t += 0.1
    assert len(seen) == len(r.big) >= 1 and all(" · " in s for s in seen)  # 'glider … · 2d → 5d'


def test_the_future_races_into_the_loop_goes_grey_and_a_move_ends_it(state_dir):
    slot = ((LAUNCH + 3700) // stream.REWIND_EVERY_S + 1) * stream.REWIND_EVERY_S + stream.FUTURE_AT_S
    assert stream.future_slot(slot + 1) == slot and stream.future_slot(slot + stream.FUTURE_S + 1) is None
    assert stream.future_slot(slot - stream.FUTURE_AT_S) is None  # :00 and :30 are the rewind's
    snap = stream.load(state_dir, now=slot - 1)
    stuck = snap.u.forecast_stuck(stream.FORECAST_GENS)
    assert stuck is not None
    snap.forecast = {"stuck_gen": stuck}
    screen = stream.Screen(snap)
    screen.tick(slot + 0.1, state_dir)
    f, t, parts = screen.future, slot + 0.1, []
    assert f is not None and f.to == stuck and f.dies == stuck + snap.u.flatline_gens
    while screen.future is not None:
        parts.append(f.part(t))
        if len(parts) % 50 == 0:
            assert screen.compose(t).size == (stream.SW, stream.SH)  # the banner, every part
        t += 0.1
        screen.tick(t, state_dir)
    assert parts[0] == "race" and "loop" in parts and parts[-1] == "dies"
    assert f.u.generation >= stuck and f.u.phase == stream.DIED  # into the loop, then grey
    assert snap.u.generation < stuck and snap.u.phase == "ALIVE"  # the live board never moved on
    screen.tick(t + 1, state_dir)
    assert screen.future is None  # once a slot
    old = stream.load(state_dir, now=slot - 1)  # someone comments while it plays: that future is gone
    screen = stream.Screen(old)
    screen.tick(slot + 1, state_dir)
    assert screen.future is not None
    screen.swap(stream.load(state_dir, after_seq=0, now=slot - 1), slot + 2, state_dir)
    assert screen.future is None


def test_the_panel_shows_a_replays_moves_as_they_land(state_dir):
    now = LAUNCH + 3700
    old = stream.load(state_dir, now=now)
    new = stream.load(state_dir, after_seq=0, now=now)
    screen = stream.Screen(old)
    screen.zoom = False
    screen.swap(new, now, state_dir)
    r = screen.replay
    assert screen.panel() is old and r.shown == r.first - 1 and not r.landed()
    last = max(s[0] for s in r.steps if s[3])  # the last step a move lands at
    screen.tick(last - 0.01)
    assert screen.panel() is old  # one still to land
    screen.tick(last + 0.01)
    assert r.landed() and screen.panel() is new and screen.snap is old  # the countdown jumps now
    assert r.shown == max(r.new)
    assert screen.compose(last + 0.5).size == (stream.SW, stream.SH)
    order = []  # the banner is drawn last, over the move labels, and the labels steer clear of it
    moves, banner = screen._moves, screen._replay_banner
    screen._moves = lambda *a, **k: (order.append(("moves", k.get("avoid"))), moves(*a, **k))[1]
    screen._replay_banner = lambda *a, **k: (order.append(("banner", None)), banner(*a, **k))[1]
    screen.compose(last + 0.6)
    assert [o for o, _ in order] == ["moves", "banner"] and order[0][1]


def test_the_legend_films_move_and_redraw_the_frame(state_dir):
    snap = stream.load(state_dir, now=LAUNCH + 3700)
    screen = stream.Screen(snap)
    t = LAUNCH + 3700.0
    a = screen.compose(t)
    assert len(screen._demos) == len(stream.LEGEND)
    k = screen.key(t)
    assert screen.key(t + 1 / stream.DEMO_RATE) != k  # the loop draws a new frame for each film frame
    loop = len(screen._demos[0][2])
    pics = {screen.compose(t + j / stream.DEMO_RATE).tobytes() for j in range(0, loop, 4)}
    assert len(pics) > 3  # the films move


def test_the_stream_paints_the_cells_and_keeps_the_paint_as_they_move(tmp_path, monkeypatch):
    import numpy as np
    import short
    for k in ("SEED", "GEN_SECONDS", "FLATLINE_HOURS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LAUNCH_TIME", str(int(LAUNCH)))
    d = str(tmp_path)
    yt = FakeYT([Comment("c1", "u1", iso(LAUNCH + 900), "glider 64,60 nw red"),
                 Comment("c2", "u2", iso(LAUNCH + 1000), "no color here")])
    for t in range(0, 3600, 600):
        tick.run(d, LAUNCH + t, lambda w: yt, KEY, thumb_path=None)
    snap = stream.load(d, now=LAUNCH + 3600 + 1200)  # ten generations past the last tick
    assert snap.paint is not None and (snap.paint == 1).any()  # red
    h = short.History(d)
    u = h.fresh()
    h.goto(u, snap.u.generation)
    assert np.array_equal(u.grid, snap.u.grid) and np.array_equal(u.paint, snap.paint)  # stepped like the log says
    img = stream.board_rgb(snap.u.grid, snap.u.phase, None, snap.paint)
    cell, _, _ = stream.geometry(snap.u.grid.shape)
    y, x = np.argwhere(snap.paint == 1)[0]
    assert tuple(img[y * cell + cell // 2, x * cell + cell // 2]) == render_paint("red")
    assert stream.Screen(snap).compose(LAUNCH + 3600 + 1200).size == (stream.SW, stream.SH)
    lit = np.ones_like(snap.u.grid)  # a new move's glow: white, but a color shows from the moment it lands
    img = stream.board_rgb(snap.u.grid, snap.u.phase, lit, snap.paint)
    assert tuple(img[y * cell + cell // 2, x * cell + cell // 2]) == render_paint("red")
    y, x = np.argwhere((snap.u.grid == 1) & (snap.paint == 0))[0]
    assert tuple(img[y * cell + cell // 2, x * cell + cell // 2]) == tuple(stream.HIGHLIGHT)
    plain = stream.load(state_dir_copy_without_color(tmp_path, d), now=LAUNCH + 3600)
    assert plain.paint is None  # nothing painted: nothing replayed


NODE_PAGE = """
const fs = require("fs"), docs = process.argv[2];
global.LifeCore = require(docs + "/life.js");
const History = require(docs + "/history.js");
const job = JSON.parse(fs.readFileSync(process.argv[3], "utf8")), out = {};
if (job.log) {  // the page's replay of the log, then 10 generations stepped on as the page does live
  const TL = new History.Timeline(History.parse(fs.readFileSync(job.log, "utf8")));
  let grid = TL.gridAt(job.gen), paint = TL.paintAt(job.gen);
  out.grid = Array.from(grid);
  out.paint = Array.from(paint);
  for (let n = 0; n < 10; n++) {
    const next = LifeCore.step(grid, TL.h, TL.w);
    paint = History.paintStep(grid, next, paint, TL.h, TL.w);
    grid = next;
  }
  out.ahead = Array.from(paint);
  out.without = Array.from(TL.without(job.g0, job.g0 + 10));  // as if the moves at g0 never landed
}
if (job.grid) {  // one step of a given board and paint
  const [h, w] = job.shape, g = Uint8Array.from(job.grid);
  out.step = Array.from(History.paintStep(g, LifeCore.step(g, h, w), Uint8Array.from(job.paint), h, w));
}
console.log(JSON.stringify(out));
"""


def run_page(tmp_path, job):
    import json
    import os
    import subprocess
    (tmp_path / "page.js").write_text(NODE_PAGE)
    (tmp_path / "job.json").write_text(json.dumps(job))
    docs = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs")
    r = subprocess.run(["node", str(tmp_path / "page.js"), docs, str(tmp_path / "job.json")],
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run the live page's JavaScript")
def test_the_live_page_paints_the_same_cells_as_the_bot_and_finds_what_each_move_did(tmp_path, monkeypatch):
    import numpy as np
    import life
    import short
    for k in ("SEED", "GEN_SECONDS", "FLATLINE_HOURS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LAUNCH_TIME", str(int(LAUNCH)))
    d = tmp_path / "state"
    yt = FakeYT([Comment("c1", "u1", iso(LAUNCH + 900), "glider 64,60 nw red"),
                 Comment("c2", "u2", iso(LAUNCH + 1000), "acorn 70,40 blue"),
                 Comment("c3", "u3", iso(LAUNCH + 1300), "no color here"),
                 Comment("c4", "u4", iso(LAUNCH + 2000), "rpent 60,44 purple")])
    for t in range(0, 7200, 600):
        tick.run(str(d), LAUNCH + t, lambda w: yt, KEY, thumb_path=None)
    h = short.History(str(d))
    u = h.fresh()
    h.goto(u, h.now_gen)
    assert len(set(u.paint[u.grid == 1].tolist())) >= 3  # several colors, and cells with none
    g0 = sorted(h.batches)[1]
    got = run_page(tmp_path, {"log": str(d / "log.jsonl"), "gen": h.now_gen, "g0": g0})
    assert got["paint"] == u.paint.ravel().tolist()
    h.goto(u, h.now_gen + 10)
    assert got["ahead"] == u.paint.ravel().tolist()
    h = short.History(str(d))  # what the page shows a move did: the same board without it
    del h.batches[g0]
    u = h.fresh()
    h.goto(u, g0 + 10)
    assert got["without"] == u.grid.ravel().tolist() and 0 < sum(got["without"]) < u.grid.size

    rng = np.random.default_rng(7)  # and the tie-breaks: a busy board, every cell a random color
    g = (rng.random((72, 128)) < 0.35).astype(np.uint8)
    paint = np.where(g == 1, rng.integers(0, 8, g.shape), 0).astype(np.uint8)
    got = run_page(tmp_path, {"grid": g.ravel().tolist(), "paint": paint.ravel().tolist(), "shape": [72, 128]})
    assert got["step"] == life.paint_step(g, life.step(g), paint).ravel().tolist()


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run the live page's JavaScript")
def test_black_erases_the_same_cells_for_the_bot_the_log_the_live_page_and_the_stream(tmp_path, monkeypatch):
    import replay
    import render
    import short
    for k in ("SEED", "GEN_SECONDS", "FLATLINE_HOURS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LAUNCH_TIME", str(int(LAUNCH)))
    d = tmp_path / "state"
    # a red acorn, then a black block over it a few generations on, then a comment that only says black
    acorn = "acorn 70,40 red"
    yt = FakeYT([Comment("c1", "u1", iso(LAUNCH + 900), acorn)])
    for t in range(0, 1800, 600):
        tick.run(str(d), LAUNCH + t, lambda w: yt, KEY, thumb_path=None)
    h = short.History(str(d))
    u = h.fresh()
    h.goto(u, h.now_gen)
    ys, xs = np.nonzero(u.grid)
    aim = f"block {xs[0]},{ys[0]}"
    yt.comments += [Comment("c2", "u2", iso(LAUNCH + 1900), f"{aim} black"),
                    Comment("c3", "u3", iso(LAUNCH + 1950), "black cats are cool")]
    for t in range(1800, 4800, 600):
        tick.run(str(d), LAUNCH + t, lambda w: yt, KEY, thumb_path=None)
    replay.verify(str(d))  # the public log still replays to the bot's state
    h = short.History(str(d))
    moves = [e for g in sorted(h.batches) for e in h.batches[g]]
    eraser = next(e for e in moves if e.get("erase"))
    assert eraser["changed"] and eraser["killed"] > 0 and render.move_text(eraser) == f"{aim} black"
    assert "erased" in render.move_label(eraser)
    said = next(e for e in moves if e is not eraser and e["command"].startswith("random"))
    assert not said.get("erase")  # no pattern named: it added cells as usual
    u = h.fresh()
    h.goto(u, h.now_gen)
    got = run_page(tmp_path, {"log": str(d / "log.jsonl"), "gen": h.now_gen, "g0": eraser["gen"]})
    assert got["grid"] == u.grid.ravel().tolist() and got["paint"] == u.paint.ravel().tolist()
    snap = stream.load(str(d), now=LAUNCH + 4800)  # stepped on to the wall clock
    h.goto(u, snap.u.generation)
    assert snap.u.generation > eraser["gen"] and np.array_equal(snap.u.grid, u.grid)
    assert stream.Screen(snap).compose(LAUNCH + 4800).size == (stream.SW, stream.SH)


def render_paint(name):
    import render
    return render.PAINT[name]


def state_dir_copy_without_color(tmp_path, d):
    out = tmp_path / "plain"
    shutil.copytree(d, out)
    log = (out / "log.jsonl").read_text().replace('"color": "red", ', "").replace(', "color": "red"', "")
    (out / "log.jsonl").write_text(log)
    return str(out)



def test_the_rewind_says_what_was_new_as_it_passes_it(state_dir):
    import json
    import os
    docs = os.path.join(os.path.dirname(os.path.abspath(state_dir)), "docs")
    os.makedirs(docs, exist_ok=True)
    with open(os.path.join(docs, "changes.json"), "w") as f:
        json.dump([{"at": LAUNCH + 600, "text": "Colors arrive"}], f)
    snap = stream.load(state_dir, now=LAUNCH + 3700)
    screen = stream.Screen(snap)
    slot = LAUNCH // stream.REWIND_EVERY_S * stream.REWIND_EVERY_S + stream.REWIND_EVERY_S
    screen.rewind = r = stream.Rewind(state_dir, slot, snap.u.generation)
    assert r.news == [(5, "Colors arrive")]  # 600 s in: generation 5
    t = slot
    while not r.news_shown:
        t += 0.1
        r.advance(t)
    assert r.news_shown[0] == "Colors arrive" and r.u.generation >= 5
    assert screen.compose(t).size == (stream.SW, stream.SH)
    assert stream.changes("/nonexistent/state", 120) == []



@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run the live page's JavaScript")
def test_the_live_pages_little_films_are_the_streams(tmp_path):
    import json
    import os
    import subprocess
    import render
    names = ["glider_se", "block", "blinker", "rpent", "acorn", "random", "cells"]
    script = tmp_path / "films.js"
    script.write_text("""
const docs = process.argv[2];
global.LifeCore = require(docs + "/life.js");
const History = require(docs + "/history.js");
const out = {};
for (const n of %s) out[n] = History.film(n, 9).map((f) => Array.from(f));
console.log(JSON.stringify(out));
""" % json.dumps(names))
    docs = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs")
    got = json.loads(subprocess.run(["node", str(script), docs], capture_output=True, text=True, check=True).stdout)
    for n in names:
        assert got[n] == [f.ravel().tolist() for f in render.demo(n, 9)], n


def test_an_erasers_shape_is_outlined_where_its_cells_died_and_fades():
    g = np.zeros((72, 128), np.uint8)
    g[10, 11] = 1  # one cell of the shape still alive (it was not hit, or came back)
    ghost = np.zeros_like(g)
    ghost[10, 10] = ghost[10, 11] = 1
    cell, = stream.geometry(g.shape)[:1]
    img = stream.board_rgb(g, "ALIVE", None, ghost=ghost)
    assert tuple(img[10 * cell + 1, 10 * cell + cell // 2]) == stream.GHOST  # the dead one: outlined
    assert tuple(img[10 * cell + cell // 2, 10 * cell + cell // 2]) != stream.GHOST  # hollow
    assert tuple(img[10 * cell + 1, 11 * cell + cell // 2]) != stream.GHOST  # the live one: drawn as usual
    faint = stream.board_rgb(g, "ALIVE", None, ghost=ghost, ghost_a=0.3)
    assert int(faint[10 * cell + 1, 10 * cell + cell // 2].astype(int).sum()) < int(img[10 * cell + 1, 10 * cell + cell // 2].astype(int).sum())
    assert np.array_equal(stream.board_rgb(g, "ALIVE", None, ghost=ghost, ghost_a=0.0), stream.board_rgb(g, "ALIVE", None))


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_the_tall_stream_goes_to_a_file_at_its_own_size(state_dir, tmp_path):
    import os
    import subprocess
    import vertical
    repo = tmp_path / "repo"
    shutil.copytree(state_dir, repo / "state")
    out = str(tmp_path / "tall.flv")
    assert stream.stream(str(repo), out, None, 1.0, False, 1500, sound=False, tall=True) == 0
    size = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                           "-of", "csv=p=0", out], capture_output=True, text=True).stdout.strip()
    assert size == f"{vertical.TW},{vertical.TH}" and os.path.getsize(out) > 10_000
    assert "vertical.py" in vertical.CODE and "vertical.py" not in stream.CODE  # its changes restart only the tall one


def test_the_tall_frame_shows_the_board_the_moves_and_each_banner(state_dir):
    import vertical
    snap = stream.load(state_dir, now=LAUNCH + 3700)
    screen = stream.Screen(snap)
    e = [x for x in snap.new if x.get("cells")] or [{"command": "glider 64,71 nw", "cells": [[64, 71], [65, 71]]}]
    screen.tags.append(stream.Tag(render_move(e[0]), [tuple(c) for c in e[0]["cells"]], LAUNCH + 3699))
    im = vertical.compose(screen, LAUNCH + 3700)
    assert im.size == (vertical.TW, vertical.TH)
    slot = LAUNCH // stream.REWIND_EVERY_S * stream.REWIND_EVERY_S + stream.REWIND_EVERY_S
    screen.rewind = stream.Rewind(state_dir, slot, snap.u.generation)
    screen.rewind.advance(slot + 5)
    got = vertical._banner_lines(screen, slot + 5)
    assert got["line1"].startswith(("REWIND", "NEW")) and "_banner" not in vars(screen)  # the wide one's own, untouched
    assert vertical.compose(screen, slot + 5).size == (vertical.TW, vertical.TH)
    screen.rewind, screen.future = None, stream.Future(snap, LAUNCH + 3700)
    assert vertical._banner_lines(screen, LAUNCH + 3710)["line1"].startswith(("THE FUTURE", "STUCK", "IT"))
    assert vertical.compose(screen, LAUNCH + 3710).size == (vertical.TW, vertical.TH)


def render_move(e):
    import render
    return render.move_label(e)


# ---- the 3D look (STREAM_LOOK=3d, board3d.py)

def test_the_3d_board_fits_its_area_with_up_still_up():
    import board3d
    v = board3d.View((72, 128))
    x0, y0, x1, y1 = v.area
    (fl, fr, nr, nl) = v.edge  # far left, far right, near right, near left
    for x, y in v.edge:
        assert x0 + board3d.PAD - 1 <= x <= x1 - board3d.PAD + 1 and y0 + board3d.PAD - 1 <= y <= y1 - board3d.PAD + 1
    assert fl[1] < nl[1] and fr[1] < nr[1]  # row 0 is at the top, as on the flat board
    assert fl[0] < fr[0] and nl[0] < nr[0]  # column 0 on the left
    assert fr[0] - fl[0] < nr[0] - nl[0]  # tipped away: the far edge is the shorter
    assert v.cx < stream.COL_X - 20 and v.bottom < stream.BOARD_Y + stream.BOARD_H + 25  # clear of the column and the text


def test_a_window_onto_the_board_numbers_the_full_boards_columns_and_rows():
    import board3d

    def labels(v):
        out = []

        class D:
            def text(self, xy, s, **kw):
                out.append(s)
        v.numbers(D(), lambda weight, size: None)
        return set(out)
    assert labels(board3d.View((72, 128))) == {str(n) for n in range(0, 128, 16)} | {str(n) for n in range(0, 72, 8)} | {"x"}
    # the creature cam's window from column 125 (it wraps), row 1: every 4th of the full board's, as they are
    assert labels(board3d.View((22, 40), origin=(125, 1), full=(72, 128), steps=(4, 4))) == \
        {str(n) for n in range(0, 37, 4)} | {"x"}


def test_the_creature_cam_looks_up_close_for_a_while_every_few_minutes_while_nothing_plays(state_dir, monkeypatch):
    monkeypatch.setattr(stream, "LOOK", "3d")
    snap = stream.load(state_dir, now=LAUNCH + 3700)
    screen = stream.Screen(snap)
    t0 = (LAUNCH + 3700) // stream.CAM_EVERY_S * stream.CAM_EVERY_S + stream.CAM_EVERY_S
    screen._last_move = (t0 - 60, [(10, 20), (11, 20), (12, 20)])
    (x0, y0), v, a = screen.cam(t0 + 5)
    assert a == 1.0 and v.shape == (stream.CAM_H, stream.CAM_W) and v.origin == (x0, y0)
    assert all((x - x0) % 128 < stream.CAM_W and (y - y0) % 72 < stream.CAM_H for x, y in screen._last_move[1])
    assert 0 < screen.cam(t0 + 0.2)[2] < 1  # fading in
    assert screen.cam(t0 + stream.CAM_HOLD_S + 1) is None  # the whole board again
    assert screen.compose(t0 + 5).size == (stream.SW, stream.SH)
    assert screen.cam(t0 + stream.CAM_EVERY_S + 5)[0] != (x0, y0)  # the next visit: the move once, then elsewhere
    screen.replay = object()  # anything playing: the whole board, its labels on their cells
    assert screen.cam(t0 + 5) is None
    screen.replay = None
    monkeypatch.setattr(stream, "CAM", False)
    assert screen.cam(t0 + 5) is None


def test_in_3d_each_new_move_replays_up_close_in_the_order_it_landed_then_any_more_on_the_whole_board(
        state_dir, monkeypatch):
    monkeypatch.setattr(stream, "LOOK", "3d")
    monkeypatch.setattr(stream, "CAM", True)
    now = LAUNCH + 3700
    old = stream.load(state_dir, now=now)
    new = stream.load(state_dir, after_seq=0, now=now)
    moves = sorted([e for e in new.new if e.get("cells")], key=lambda e: e["gen"])
    assert len(moves) == 2
    said = []

    def watch(screen):
        screen._banner = lambda d, sh, y0, line1, line2, frac: said.append((line1, line2))
        return screen

    def play(screen, until):
        seen, t = [], now
        while screen.replay and t < until:
            r = screen.replay
            t += 0.05
            screen.tick(t)
            if screen.replay is None:
                break
            seen.append((r.shot, r.phase, r.shown, r.u.generation))
            if r.phase == "enhance" and r.shot is not None:  # zooming in: the whole board, blown up a little more
                assert screen._zoom() is None and not np.array_equal(screen._enhance(screen._board3d(t), 0.0),
                                                                     screen._enhance(screen._board3d(t), 1.0))
            if r.shot is not None and r.shown == r.zoomed[r.shot]["gen"]:  # its landing: its cells alive, only its lit
                e = r.zoomed[r.shot]
                assert all(r.u.grid[y % 72, x % 128] == 1 for x, y in e["cells"])
                assert {(x, y) for x, y in r.lit} == {tuple(c) for c in e["cells"]}
            assert screen.compose(t).size == (stream.SW, stream.SH)
        return seen, t

    # both up close, one after the other, in the order they landed; then the live board
    screen = watch(stream.Screen(old))
    screen.swap(new, now, state_dir)
    r = screen.replay
    assert r.zoomed == moves and r.shot == 0 and r.u.generation == r.first and r.frames is not None
    for (x0, y0), e, found in zip(r.shots, r.zoomed, r.targeted):  # each window holds its move
        assert all((x - x0) % 128 < stream.CAM_W and (y - y0) % 72 < stream.CAM_H for x, y in e["cells"])
        assert found == (0 <= x0 <= 128 - stream.CAM_W and 0 <= y0 <= 72 - stream.CAM_H)  # on the board: found first
    assert r.targeted == [False, True]  # the glider at 64,71 is on the board's bottom edge (it wraps to the top)
    assert r.close() and screen._zoom()[0] == r.shots[0]  # so it goes straight in
    seen, t = play(screen, now + 30)
    assert [s for s, *_ in seen if s is not None] == sorted(s for s, *_ in seen if s is not None)  # in order
    phases = [p for s, p, *_ in seen if s == 1]  # the other is found on the whole board first: brackets, the zoom, in
    assert phases[0] == "target" and "enhance" in phases and phases[-1] is None
    assert phases.index("enhance") > phases.index("target") and phases.index(None) > phases.index("enhance")
    assert {s for s, *_ in seen} == {0, 1}  # no whole-board part: none left over
    assert screen.replay is None and screen.snap is new and len(screen.tags) == 2
    assert r.end - r.start <= stream.ZOOM_MAX * (stream.TARGET_S + stream.ENHANCE_S + stream.ZOOM_HOLD_S
                                                 + stream.ZOOM_LAND_S + stream.ZOOM_GENS * stream.ZOOM_GEN_S) + 1e-6
    assert said[0][0] == "NEW MOVE · 1 of 2" and said[0][1].startswith("from a comment")
    assert any(a == "NEW MOVE · 2 of 2" for a, _ in said)
    # in and out of each close-up, the board fades: here, back out to the live board
    screen.compose(t + 0.05)
    assert screen._zoom_k is None and screen._zoom_fade is not None
    # just one up close: the other lands after it, on the whole board, which ends on the live board
    monkeypatch.setattr(stream, "ZOOM_MAX", 1)
    said.clear()
    screen = watch(stream.Screen(old))
    screen.swap(new, now, state_dir)
    r = screen.replay
    seen, _ = play(screen, now + 30)
    assert [s for s, *_ in seen][0] == 0 and [s for s, *_ in seen][-1] is None
    assert np.array_equal(r.u.grid, new.u.grid) and screen.snap is new and len(screen.tags) == 2
    assert ("NEW MOVE · 2 of 2", ) == tuple({a for a, _ in said if not a.endswith("1 of 2")})
    # the tall stream (flat) and moves from long ago: the whole board, as before
    screen = stream.Screen(old)
    screen.zoom = False
    screen.swap(new, now, state_dir)
    assert screen.replay.shots == [] and screen.replay.shot is None and screen._zoom() is None
    monkeypatch.setattr(stream, "ZOOM_SPAN_MAX", 0)
    screen = stream.Screen(old)
    screen.swap(new, now, state_dir)
    assert screen.replay.shots == [] or screen.replay.live == screen.replay.first


def test_new_moves_during_the_creature_cam_wait_for_it_to_pull_back_and_it_does_not_cut_back_in(
        state_dir, monkeypatch):
    monkeypatch.setattr(stream, "LOOK", "3d")
    monkeypatch.setattr(stream, "CAM", True)
    now = LAUNCH + 3700
    old = stream.load(state_dir, now=now)
    new = stream.load(state_dir, after_seq=0, now=now)
    t0 = now // stream.CAM_EVERY_S * stream.CAM_EVERY_S + stream.CAM_EVERY_S  # a creature cam visit starts
    screen = stream.Screen(old)
    assert screen.cam(t0 + 5)[2] == 1.0  # up close somewhere
    screen.swap(new, t0 + 5, state_dir)
    assert screen.replay is None and screen._pending is not None  # not yet: the cam first pulls back
    assert 0 < screen.cam(t0 + 5 + stream.CAM_FADE_S / 2)[2] < 1  # fading out, from the same spot
    assert screen.compose(t0 + 5.2).size == (stream.SW, stream.SH)
    screen.tick(t0 + 5 + stream.CAM_FADE_S + 0.01)
    assert screen.replay is not None and screen._pending is None and screen.cam(t0 + 6.5) is None
    t = t0 + 6
    while screen.replay and t < t0 + 40:
        t += 0.1
        screen.tick(t)
    assert screen.replay is None and screen.snap is new and len(screen.tags) == len(new.new)
    assert screen.cam(t0 + 14) is None  # that visit is over for good: no cut back into a close-up
    assert screen.cam(t0 + stream.CAM_EVERY_S + 5) is not None  # the next one comes as usual
    # a replay that ends inside a visit's time doesn't cut into it either
    screen = stream.Screen(old)
    screen.swap(new, t0 - 3, state_dir)
    for k in range(1, 400):
        if screen.replay is None:
            break
        screen.tick(t0 - 3 + 0.1 * k)
    assert screen.replay is None and t0 < t0 - 3 + 0.1 * k < t0 + stream.CAM_HOLD_S  # it ended in the visit's time
    assert screen.cam(t0 + 14) is None


def test_a_moves_label_says_in_words_what_it_did_to_the_time_left():
    words = lambda before, after: stream.effect_words(  # noqa: E731
        {"gen": 12823, "before": before, "after": after}, 720, 120)
    assert words(13377, 15490) == "+3 days to live"  # 1d 18h left before it, 4d 16h after
    assert words(15490, 13377) == "−3 days to live"
    assert words(13377, 13400) == "still 2 days to live"  # (under an hour's difference)
    assert words(13377, 13377 + 150) == "+5 hours to live"
    assert words(13377, None) == "no end in sight now" and words(None, None) == "no end in sight"
    assert words(None, 13377) == "now 2 days to live"
    assert stream.effect_words(None, 720, 120) == ""
    assert stream.span_words(1800) == "30 min" and stream.span_words(86400) == "1 day"


def test_in_3d_a_moves_label_and_ripple_land_on_its_cells(state_dir, monkeypatch):
    monkeypatch.setattr(stream, "LOOK", "3d")
    snap = stream.load(state_dir, now=LAUNCH + 3700)
    screen = stream.Screen(snap)
    assert screen.look3d
    v = screen.view(snap.u.grid.shape)
    cells = [(30, 20), (31, 20), (32, 20)]
    cx, cy = screen._centre(cells, snap.u.grid.shape)
    a, b = v.at([(31, 20), (32, 21)])  # the middle cell's far-left and near-right corners
    assert a[0] < cx < b[0] and a[1] < cy < b[1]
    wrapped = [(127, 5), (0, 5), (1, 5)]  # across the torus edge: the centre is cell 0, not the board's middle
    cx, _ = screen._centre(wrapped, snap.u.grid.shape)
    assert abs(cx - v.at([(0.5, 5.5)])[0, 0]) < 1
    # the frame: full size, with the latest moves' labels and ripples, live and while a rewind plays
    newer = stream.load(state_dir, after_seq=0, now=LAUNCH + 3700)
    screen.swap(newer, LAUNCH + 3700)
    assert screen.compose(LAUNCH + 3701).size == (stream.SW, stream.SH)
    now = LAUNCH + 3600 + 10
    screen = stream.Screen(stream.load(state_dir, now=now))
    screen.tick(now, state_dir)
    assert screen.rewind is not None and screen.compose(now).size == (stream.SW, stream.SH)


def test_zen_is_the_default_and_flat_still_draws(state_dir, monkeypatch):
    monkeypatch.delenv("STREAM_LOOK", raising=False)
    import importlib
    assert importlib.reload(stream).LOOK == "zen"
    monkeypatch.setattr(stream, "LOOK", "flat")
    screen = stream.Screen(stream.load(state_dir, now=LAUNCH + 3700))
    assert not screen.look3d and screen.compose(LAUNCH + 3700).size == (stream.SW, stream.SH)


def test_a_slow_3d_live_board_draws_simpler_then_flat(state_dir, monkeypatch):
    monkeypatch.setattr(stream, "LOOK", "3d")
    monkeypatch.setattr(stream, "LOOK_BUDGET_S", 0.0)  # every board too slow
    screen = stream.Screen(stream.load(state_dir, now=LAUNCH + 3700))
    seen = []
    for k in range(3 * stream.LOOK_SAMPLES):
        screen._timed(lambda: None)
        seen.append(screen.simpler)
    assert seen[stream.LOOK_SAMPLES - 1] == 1 and seen[2 * stream.LOOK_SAMPLES - 1] == 2
    assert screen.simpler == 3 and not screen.look3d  # flat, and it goes on drawing
    assert screen.compose(LAUNCH + 3700).size == (stream.SW, stream.SH)


def test_a_slow_machine_plays_the_past_in_3d_with_fewer_boards(state_dir, monkeypatch):
    import board3d
    monkeypatch.setattr(stream, "LOOK", "3d")
    now = LAUNCH + 3600 + 10  # a rewind: a new board every frame
    screen = stream.Screen(stream.load(state_dir, now=now))
    screen.tick(now, state_dir)
    drawn, real, clock = [], board3d.View.render, [0.0]

    def slow(self, *a, **k):  # each board takes 0.12 s (on the clock the screen times it by)
        drawn.append(k)
        clock[0] += 0.12
        return real(self, *a, **k)
    monkeypatch.setattr(board3d.View, "render", slow)
    monkeypatch.setattr(stream.time, "perf_counter", lambda: clock[0])
    for k in range(0, 11):
        assert screen.compose(now + k * 0.1).size == (stream.SW, stream.SH)
    assert 4 <= len(drawn) <= 6  # a board every other frame: 0.12 s of every 0.2 (PLAY_SHARE), and it keeps moving
    assert screen.look3d and screen.simpler == 0  # still 3D
    assert all(k.get("glow") is False and k.get("ss") == 1 for k in drawn)  # drawn plain


def test_in_3d_new_cells_rise_and_dying_ones_sink():
    import board3d
    import stream as st
    from universe import ALIVE
    v = board3d.View((72, 128))
    grid = np.zeros((72, 128), np.uint8)
    grid[30:32, 60:62] = 1  # a block, standing
    born = grid.copy()
    born[40, 40] = 1
    full = v.render(born, ALIVE, font=st.font, glow=False)
    assert np.array_equal(v.render(born, ALIVE, before=grid, rise=1.0, font=st.font, glow=False), full)
    half = v.render(born, ALIVE, before=grid, rise=0.5, font=st.font, glow=False)
    none = v.render(grid, ALIVE, font=st.font, glow=False)
    assert not np.array_equal(half, full) and not np.array_equal(half, none)  # on its way up
    sinking = v.render(grid, ALIVE, before=born, rise=0.5, font=st.font, glow=False)
    assert np.array_equal(sinking, half)  # dying sinks the way being born rises


def test_a_rewind_drawn_ahead_plays_from_its_frames(state_dir, tmp_path, monkeypatch):
    import board3d
    monkeypatch.setattr(stream, "LOOK", "3d")
    monkeypatch.setattr(stream, "CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(stream, "REWIND_S", 1.0)  # ten frames
    slot = LAUNCH + 3600.0
    out = stream.prebuild_rewind(_repo_of(state_dir, tmp_path), slot)
    assert sorted(n for n in os.listdir(out) if n.endswith(".png")) == sorted(f"{k}.png" for k in range(10))
    assert os.path.exists(os.path.join(out, "done"))
    screen = stream.Screen(stream.load(state_dir, now=slot))
    screen.tick(slot, state_dir)
    assert screen.rewind is not None
    drawn, real = [], board3d.View.render
    monkeypatch.setattr(board3d.View, "render", lambda self, *a, **k: drawn.append(1) or real(self, *a, **k))
    gens = []
    for k in range(10):
        screen.tick(slot + k * 0.1, state_dir)
        gens.append(screen.rewind.u.generation)
        assert screen.compose(slot + k * 0.1).size == (stream.SW, stream.SH)
    assert gens[-1] > gens[0] and drawn == []  # it played on, every board from the frames drawn ahead
    # a move logged since: from its generation on, the boards are drawn as they play
    screen = stream.Screen(stream.load(state_dir, now=slot))
    screen.tick(slot, state_dir)
    late = screen.rewind.end // 2
    screen.rewind.h.batches[late] = []
    for k in range(10):
        screen.tick(slot + k * 0.1, state_dir)
        screen.compose(slot + k * 0.1)
    assert 0 < len(drawn) < 10  # the early half from the frames, the late half drawn live


def _repo_of(state_dir, tmp_path):
    """prebuild_rewind takes the repo; the fixture's state is its own folder: a repo around a link to it."""
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    if not (repo / "state").exists():
        (repo / "state").symlink_to(state_dir)
    return str(repo)


def test_the_prebuilder_starts_once_per_rewind_and_clears_old_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(stream, "CACHE", str(tmp_path))
    started = []

    class Proc:
        def poll(self):
            return 0
    monkeypatch.setattr(stream.subprocess, "Popen", lambda cmd, **k: started.append(cmd) or Proc())
    (tmp_path / "rewind-100").mkdir()
    p = stream.Prebuilder("/repo")
    slot = 10 * stream.REWIND_EVERY_S
    p.poll(slot - stream.PREBUILD_LEAD_S - 5)
    assert started == []  # too early
    p.poll(slot - stream.PREBUILD_LEAD_S + 5)
    p.poll(slot - stream.PREBUILD_LEAD_S + 6)
    assert len(started) == 1 and started[0][-1] == str(int(slot)) and "--prebuild-rewind" in started[0]
    assert not (tmp_path / "rewind-100").exists()  # an old one, gone


def test_what_a_comment_did_stays_boxed_for_two_hours_and_follows_the_difference(state_dir, monkeypatch):
    snap = stream.load(state_dir, now=LAUNCH + 3700)
    landed = {b[0]["command"].split()[0]: (g, wo) for g, b, wo in snap.effects_without}
    assert set(landed) == {"glider", "random"}  # each landed alone, both under two hours ago
    g, wo = landed["glider"]
    assert wo.generation == snap.u.generation  # the board as if it never came, at the same generation
    diff = (snap.u.grid > 0) != (wo.grid > 0)
    assert diff.any()
    screen = stream.Screen(snap)
    h, w = snap.u.grid.shape
    box, label = next((b[0], b[1]) for b in screen._effect_boxes((h, w)) if b[1].startswith("glider"))
    ys, xs = np.nonzero(diff)  # every changed cell is inside the box (which may run past the board's edge)
    assert all((x + 0.5 - box[0]) % w <= box[2] - box[0] and (y + 0.5 - box[1]) % h <= box[3] - box[1]
               for x, y in zip(xs, ys))
    for look in ("3d", "flat"):  # drawn in both looks, beside its command and how long ago
        monkeypatch.setattr(stream, "LOOK", look)
        s2 = stream.Screen(snap)
        im = s2.compose(LAUNCH + 3700)
        assert im.size == (stream.SW, stream.SH)
    # the boards without each comment keep pace with the live one
    screen.tick(LAUNCH + 3700 + 3 * 120)
    assert all(w_.generation == screen.snap.u.generation for _, _, w_ in screen.snap.effects_without)
    # two hours after it landed, its box is gone
    screen.tick(LAUNCH + (g + stream.EFFECT_GENS) * 120 + 1)
    assert not any(b[1].startswith("glider") for b in screen._effect_boxes((h, w)))


def test_a_burst_of_comments_far_apart_gets_a_box_per_move():
    class H:
        genesis = {"shape": [72, 128]}
        batches = {100: [{"command": "acorn 10,10", "cells": [(10, 10)]}, {"command": "acorn 70,40", "cells": [(70, 40)]},
                         {"command": "block 5,5 black", "cells": [(5, 5)], "erase": True}],
                   90: [{"command": "acorn 10,10", "cells": [(10, 10)]}, {"command": "acorn 20,14", "cells": [(20, 14)]}],
                   10: [{"command": "acorn 1,1", "cells": [(1, 1)]}]}
    picks = stream.effect_picks(H, 100)
    assert picks == [(100, (0,)), (100, (1,)), (90, (0, 1))]  # spread: one each (not the eraser); close: shared; old: none


def test_a_burst_of_comments_far_apart_is_not_close_together():
    near = [{"command": "acorn 10,10", "cells": [(10, 10), (11, 10)]}, {"command": "acorn 20,14", "cells": [(20, 14)]}]
    far = [{"command": "acorn 10,10", "cells": [(10, 10)]}, {"command": "acorn 70,40", "cells": [(70, 40)]}]
    wrap = [{"command": "block 1,1", "cells": [(1, 1)]}, {"command": "block 126,1", "cells": [(126, 1)]}]
    eraser = [{"command": "block 1,1 black", "cells": [(1, 1)], "erase": True}]
    assert stream.close_together(near, (72, 128)) and stream.close_together(wrap, (72, 128))
    assert not stream.close_together(far, (72, 128)) and not stream.close_together(eraser, (72, 128))


def test_the_knit_look_draws_the_same_board_as_stitches(state_dir, monkeypatch):
    snap = stream.load(state_dir, now=LAUNCH + 3700)
    u = snap.u
    flat = stream.board_rgb(u.grid, u.phase, None, snap.paint, None, None)
    knit = stream.board_knit(u.grid, u.phase, None, snap.paint, None, None)
    assert knit.shape == flat.shape and knit.dtype == np.uint8
    cell = stream.geometry(u.grid.shape)[0]
    h, w = u.grid.shape
    per_cell = knit.reshape(h, cell, w, cell, 3).mean((1, 3))  # each stitch's average colour
    dead, alive = per_cell[u.grid == 0], per_cell[u.grid == 1]
    assert dead.mean(0)[0] > 120 and dead.mean(0)[0] > dead.mean(0)[2]  # warm cream wool
    assert alive.mean() < dead.mean()  # coloured stitches are darker than the cream
    assert np.array_equal(stream.board_knit(u.grid, u.phase, None, snap.paint, None, None), knit)  # from the cache
    monkeypatch.setattr(stream, "LOOK", "knit")
    im = stream.Screen(snap).compose(LAUNCH + 3700)
    assert im.size == (stream.SW, stream.SH)


def test_the_zen_look_draws_the_same_board_as_stones(state_dir, monkeypatch, tmp_path):
    monkeypatch.setenv("STILL_LIFE_CACHE", str(tmp_path))
    monkeypatch.setattr(stream.zen_look, "_tiles", {})  # (baked afresh here, whatever ran before)
    snap = stream.load(state_dir, now=LAUNCH + 3700)
    u = snap.u
    flat = stream.board_rgb(u.grid, u.phase, None, snap.paint, None, None)
    zen = stream.board_zen(u.grid, u.phase, None, snap.paint, None, None)
    assert zen.shape == flat.shape and zen.dtype == np.uint8
    cell = stream.geometry(u.grid.shape)[0]
    h, w = u.grid.shape
    per_cell = zen.reshape(h, cell, w, cell, 3).astype(float)
    centre = per_cell[:, cell // 2 - 1:cell // 2 + 2, :, cell // 2 - 1:cell // 2 + 2].mean((1, 3))  # each cell's middle
    dead, alive = centre[u.grid == 0], centre[u.grid == 1]
    assert dead.mean(0)[0] > 190 and dead.mean(0)[0] > dead.mean(0)[2]  # pale warm sand
    assert alive.mean() < dead.mean() - 25  # a stone in every living cell
    assert np.array_equal(stream.board_zen(u.grid, u.phase, None, snap.paint, None, None), zen)  # the same tiles
    assert list(tmp_path.glob("zen_*.npy"))  # (and kept on disk for the next start)
    gone = stream.board_zen(u.grid, stream.DIED, None, snap.paint, None, None)  # a dead garden: grey and still
    assert np.abs(gone.astype(int) - gone.mean(2, keepdims=True)).max() < 25
    # half way between two generations: a newborn stone is there but smaller, its ring already in the sand
    g = np.zeros((h, w), np.uint8)
    g[10, 10:13] = 1
    nxt = stream.life.step(g)
    mid = stream.board_zen(nxt, u.phase, None, None, None, None, small=g != nxt, alive=(g | nxt) == 1)
    full = stream.board_zen(nxt, u.phase, None, None, None, None)
    sand = stream.board_zen(np.zeros_like(g), u.phase, None, None, None, None)
    born = [(y, x) for y, x in zip(*np.nonzero(nxt & ~g))]
    y, x = born[0]
    px = lambda im: im[y * cell:(y + 1) * cell, x * cell:(x + 1) * cell].astype(int)  # noqa: E731
    stone_px = lambda im: (np.abs(px(im) - px(sand)).sum(2) > 60).sum()  # noqa: E731
    assert 0 < stone_px(mid) < stone_px(full)
    monkeypatch.setattr(stream, "LOOK", "zen")
    screen = stream.Screen(snap)
    assert screen.zen and screen.light
    im = screen.compose(LAUNCH + 3700)
    assert im.size == (stream.SW, stream.SH)
    # the petals: drawn over a frame, touching only their own pixels, and put back exactly
    base = np.asarray(im)
    buf = base.copy()
    petals = screen.petals()
    petals.forget()
    petals.draw(buf, base, LAUNCH + 3700.0)
    changed = np.any(buf != base, axis=2)
    assert 0 < changed.sum() < 0.01 * changed.size
    ys, xs = np.nonzero(changed)
    left, top = stream.geometry(u.grid.shape)[1:]
    assert ys.min() >= top and xs.min() >= left and ys.max() < top + h * cell and xs.max() < left + w * cell
    petals.draw(buf, base, LAUNCH + 3700.0, on=False)
    assert np.array_equal(buf, base)
    # the legend's films, zoomed in: a glider's stones fill much of its little garden
    film = stream.render.demo("glider_se", stream.DEMO_BOX)
    n, cp, wins = screen._film_window(film)
    assert n == 5 and cp * n >= stream.DEMO_BOX * screen.demo_cell and len(wins) == len(film)


def test_the_music_never_stops_and_the_board_seeds_its_tune():
    import numpy as np
    import stream_audio as sa
    n = sa.SR // 10

    def run(board, comments=0, seconds=8):
        s = sa.Soundtrack()
        s.set_phase("ALIVE")
        s.set_board(board)
        for _ in range(comments):
            s.landed(10, 128)
        pcm = np.frombuffer(b"".join(s.chunk(n) for _ in range(seconds * 10)), "<i2").astype(float)
        return s, pcm
    a = np.zeros((72, 128), np.uint8)
    a[20:24, 30:34] = 1
    b = a.copy()
    b[50, 60] = 1  # one cell different
    sa_, pa = run(a)
    sa2, pa2 = run(a.copy())
    sb, pb = run(b)
    assert sa_.step_k >= 20  # an eighth every 0.375 s, all the time
    half = sa.SR  # half a second of interleaved stereo
    win = [np.sqrt((pa[k:k + half] ** 2).mean()) for k in range(3 * half, len(pa) - half, half)]  # (after the start)
    assert min(win) > 0.3 * max(win)  # continuous: no silences
    assert np.array_equal(pa, pa2) and not np.array_equal(pa, pb)  # the same board, the same tune; a change, a new one
    sc, _ = run(a, comments=3)
    assert sc.activity > sa_.activity  # comments liven it up
    s3 = sa.Soundtrack()
    s3.set_phase("DIED")
    s3.set_board(a)
    for _ in range(20):
        s3.chunk(n)
    assert s3.step_k == 0  # no music once it has died


def test_the_zen_look_has_the_zen_gardens_sound_and_the_others_keep_theirs():
    import numpy as np
    import stream_audio as sa
    assert type(sa.make("zen")) is sa.ZenSoundtrack
    assert all(type(sa.make(look)) is sa.Soundtrack for look in ("knit", "3d", "flat"))
    n = sa.SR // 10

    def run(look, board, seconds=8, events=None):
        s = sa.make(look)
        s.set_phase("ALIVE")
        s.set_board(board)
        if events:
            events(s)
        return s, np.frombuffer(b"".join(s.chunk(n) for _ in range(seconds * 10)), "<i2").astype(float)
    a = np.zeros((72, 128), np.uint8)
    a[20:24, 30:34] = 1
    b = a.copy()
    b[50, 60] = 1
    _, pa = run("zen", a)
    _, pa2 = run("zen", a.copy())
    _, pb = run("zen", b)
    assert np.array_equal(pa, pa2) and not np.array_equal(pa, pb)  # still the music made from the board
    half = sa.SR
    for swells in (False, True):  # B (the default: the handpan over the fuller bed) and A (with the bowl swells)
        z = sa.make("zen")
        z.SWELLS = swells
        z.set_phase("ALIVE")
        z.set_board(a)
        pc = np.frombuffer(b"".join(z.chunk(n) for _ in range(140)), "<i2").astype(float)
        win = [np.sqrt((pc[k:k + half] ** 2).mean()) for k in range(6 * half, len(pc) - half, half)]  # past the bed's fade-in
        assert min(win) > 0.3 * max(win) and np.abs(pc).max() < 32767, swells  # continuous, never clipping
    _, pk = run("knit", a)
    rms = lambda x: np.sqrt((x[2 * 3 * half:] ** 2).mean())  # noqa: E731
    _, pl = run("zen", a, 30)
    _, pkl = run("knit", a, 30)
    assert abs(20 * np.log10(rms(pl) / rms(pkl))) < 1.5  # as loud as the sweater's music (over 24 s: B breathes more)
    # births (stone toks) are heard over the music; deaths are silent; nothing made of noise (no breeze, shh or swish)
    before, after = np.zeros((72, 128), np.uint8), np.zeros((72, 128), np.uint8)
    after[10:14, 20:24] = 1
    _, gen = run("zen", a, 3, lambda s: s.generation(before, after))
    _, still = run("zen", a, 3)
    assert np.sqrt(((gen - still) ** 2).mean()) > 0.1 * np.sqrt((still ** 2).mean())
    s = sa.make("zen")
    s.set_phase("ALIVE")
    s.generation(after, before)  # 16 cells die
    assert not s.buf.any() and s.fire is None
    # the handpan alone over the bed (no bowl swells): still continuous, still as loud
    z = sa.make("zen")
    z.SWELLS = False  # (the default; A, with the swells, is SWELLS = True)
    z.set_phase("ALIVE")
    z.set_board(a)
    pz = np.frombuffer(b"".join(z.chunk(n) for _ in range(80)), "<i2").astype(float)
    assert abs(20 * np.log10(rms(pz) / rms(pk))) < 3 and np.abs(pz).max() < 32767
    # a comment lands: its toks, then the temple bell (its 293.66 Hz the strongest note of what the landing added)
    s = sa.make("zen")
    s.set_phase("ALIVE")
    s.landed(64, 128)
    x = s.buf[0, :int(2.5 * sa.SR)]
    f = np.fft.rfftfreq(len(x), 1 / sa.SR)
    spec = np.abs(np.fft.rfft(x))
    assert abs(f[np.argmax(spec * (f > 150))] - sa.ZEN_BELL) < 3
    # the wind chimes: now and then, well apart
    s = sa.make("zen")
    s.set_phase("ALIVE")
    times = []
    for _ in range(int(300 * 10)):  # five minutes
        before_next = s.chime_next
        s.chunk(n)
        if s.chime_next != before_next:
            times.append(before_next / sa.SR)
    gaps = np.diff(times)
    assert len(times) >= 4 and gaps.min() >= sa.ZEN_CHIME_EVERY[0]
    # a dead garden: no music, the last bowl fades away
    s = sa.make("zen")
    s.set_phase("ALIVE")
    s.set_phase("DIED")
    for _ in range(80):
        s.chunk(n)
    assert s.step_k == 0 and np.abs(np.frombuffer(s.chunk(n), "<i2")).max() < 32767 * 10 ** (-45 / 20)


def test_a_moves_label_says_where_it_came_from(state_dir):
    snap = stream.load(state_dir, now=LAUNCH + 3700)
    snap.video_names = {"abc123": "the Day 29 Short"}
    assert stream.source({"via": "chat"}, snap) == " · from chat"
    assert stream.source({"via": "abc123"}, snap) == " · from the Day 29 Short"
    assert stream.source({"via": snap.video}, snap) == " · from the video"
    assert stream.source({"via": "zzz"}, snap) == " · from a Short" and stream.source({}, snap) == ""
    tag = stream.Screen._tag(snap, {"gen": 1, "command": "acorn 3,4", "cells": [[3, 4]], "via": "chat"}, 0.0)
    assert "acorn 3,4" in tag.text and "from chat" in tag.text


def test_new_moves_stop_a_rewind_and_replay_at_once(state_dir):
    now = LAUNCH + 3600 + 10  # 10 s into a rewind
    old = stream.load(state_dir, now=now)
    screen = stream.Screen(old)
    screen.zoom = False
    screen.tick(now, state_dir)
    assert screen.rewind is not None
    screen.swap(stream.load(state_dir, after_seq=0, now=now), now, state_dir)
    assert screen.rewind is None and screen.replay is not None  # the moves are seen, not hidden behind the past


def test_a_shape_showcase_plays_between_the_shows_and_a_move_ends_it(state_dir):
    import commands
    slot = stream.showcase_slot(LAUNCH + stream.REWIND_S + 8 + 1)
    assert slot == LAUNCH + stream.REWIND_S + 8
    assert stream.showcase_slot(LAUNCH + stream.REWIND_S + 8 + stream.SHOWCASE_S + 1) is None
    now = slot + 5
    old = stream.load(state_dir, now=now)
    screen = stream.Screen(old)
    screen.tick(now, state_dir)
    s = screen.future
    assert isinstance(s, stream.Showcase) and s.word in commands.SHAPES and s.u.generation > 0
    assert screen.compose(now).size == (stream.SW, stream.SH)
    screen.swap(stream.load(state_dir, after_seq=0, now=now), now, state_dir)
    assert screen.future is None
