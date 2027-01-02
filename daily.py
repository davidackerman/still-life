"""The daily Short: once a day, a recap (or a planned kind of Short), posted as a Short
whose comments feed the same universe.

Runs inside the scheduled tick, on the first run after each of SLOTS_ET (now
only 8 PM in New York); a late run still posts that slot's Short, until the next
slot or midnight, and a failed one waits for the next slot. DAILY_SHORT (a repository variable) decides what it does:

    off   nothing (default)
    dry   render it, attach it to the workflow run, open an issue; no upload
    live  also upload it (public), register it so its comments play, and post
    its status comment (the owner may pin it and set its Related video in
    Studio later: the API can't do either)

A marker in the description finds an upload again if a run dies half way, so
a day is never posted twice.
"""

from __future__ import annotations

import datetime as dt
import os
from zoneinfo import ZoneInfo

import render
from universe import ALIVE, DIED

ET = ZoneInfo("America/New_York")
# One Short a day, at 8 PM in New York, from 2026-11-19. Each Short is shown to about the
# same number of people (unique reach 1,017-1,118 for the first six, whether 40% or 97%
# of it was watched), so a second a day was a second audience, but the Blender-made
# Shorts (posted by hand into the slot, the best yet) take most of a day to make. With
# more than one slot, the later ones are the evening Shorts. (One a day at 6 PM until
# 2026-11-12, then 2 PM until 2026-11-15, then noon and 8 PM until 2026-11-18.)
SLOTS_ET = (20,)
# These slots' Shorts go out to subscribers (their subscriptions feed and a notification).
# Noon was left out on 2026-11-16 and got 1 view in its first 36 minutes, none from the
# Shorts feed (earlier Shorts: 9-88 in 30), so both do: the API's notifySubscribers=False
# seems to keep a Short out of the subscriptions feed too, the early viewers every Short had.
NOTIFY_SLOTS = SLOTS_ET
# A date's extra slots (New York), as well as SLOTS_ET; they notify subscribers too. Sun Nov 22
# (Day 15): the countdown at noon, then the week's summary (the rewind) at 8 PM, as on Sun Nov 15
# (the day's two Shorts: 23 and 22 comments; the 3D tree Shorts at 8 PM on Nov 20-21: 5 and 2).
# Tue Nov 24 (Day 17): a noon one as well, the 9-second Blender creature countdown (posted by hand into the slot).
EXTRA_SLOTS = {"2026-11-22": (12,), "2026-11-24": (12,)}
# A hand upload for a slot (its marker in the description) is looked for in the hours before that slot and adopted
# as soon as it's up (adopt_early), so its comments play and its status comment goes up then, not at the slot.
# Dec 2: the Day 25 evening Short went up at 6:36 PM and a comment at 6:51 PM waited for the 8 PM run.
EARLY_HOURS = 12  # Dec 13: was 4; a Short posted at 1:10 PM waited till 4 PM for its comments (from 8 AM now)
EARLY_EVERY_S = 600  # a look every 10 minutes: 2 quota units each, at most ~144 a day
LIVE_ALERTS = False  # a GitHub issue for every Short that goes live: off for now (the owner, Nov 24)
RECAP_HOURS = 24  # the first slot's recap; a later slot's covers the hours since the slot before it
OUT = os.path.join("out", "daily.mp4")
LIVE = "davidackerman.github.io/still-life"


def today(now: float) -> str:
    """The New York date (the day a Short is posted for)."""
    return dt.datetime.fromtimestamp(now, ET).date().isoformat()


def slots(now: float) -> tuple[int, ...]:
    """The slots on `now`'s New York date: SLOTS_ET and that date's EXTRA_SLOTS."""
    return tuple(sorted(set(SLOTS_ET) | set(EXTRA_SLOTS.get(today(now), ()))))


def slot(now: float) -> int | None:
    """The slot (its New York hour) that `now` falls in: the latest one begun today."""
    hour = dt.datetime.fromtimestamp(now, ET).hour
    begun = [s for s in slots(now) if s <= hour]
    return begun[-1] if begun else None


def due(world_or_state, now: float) -> bool:
    """The first run in a slot that hasn't had its Short (posted, or tried and
    failed). Takes the World, or the state.json dict (as the workflow reads it).
    A record from before the slots (no "slot") counts as the first slot."""
    if isinstance(world_or_state, dict):
        phase, last = world_or_state["universe"]["phase"], world_or_state.get("daily") or {}
    else:
        phase, last = world_or_state.universe.phase, world_or_state.daily or {}
    s = slot(now)
    if phase == DIED or s is None:
        return False
    return (last.get("date") or "", last.get("slot", SLOTS_ET[0])) < (today(now), s)


def day_number(world) -> int:
    return int(world.universe.generation * world.gen_seconds // 86400) + 1


def marker(world, day: int, at: int | None = None) -> str:
    """Found in the description again if a run dies half way. One per slot: neither
    slot's marker is part of the other's."""
    return f"still-life universe {world.universe_no} day {day}" + (f" slot {at}" if at is not None else "")


def stream_title(world, day: int) -> str:
    """The 24/7 stream's title. Dec 3, 2026 (the owner): an ambient, living-art framing to reach beyond the
    13-17-year-old boys the countdowns drew; until then "This stream dies if nobody chats · Game of Life,
    Universe N, Day D". Universe 1 keeps the plain day count; later ones say which universe."""
    which = "" if world.universe_no == 1 else f"Universe {world.universe_no}, "
    return f"A living world you can touch · say anything to drop a stone · Game of Life 24/7, {which}Day {day}"


# Each slot's kind of Short, unless PLAN says otherwise: noon, the stranger (what one real
# comment did, for people who've never seen this universe); 8 PM, the countdown (how
# long it has, and the live chat). Either falls back to the recap when it has nothing
# true to say (nothing moved its fate much; no loop in sight). From 2026-11-16.
DEFAULT_KINDS = {12: "stranger", 20: "countdown"}
# Which kind of Short posts on a New York date: a kind (the first slot's) or {slot: kind};
# every other slot, its DEFAULT_KINDS kind.
PLAN = {"2026-11-14": "flight",  # Sat Nov 14 (Day 7): the glider Short (short.build_flight)
        "2026-11-15": {20: "rewind"},  # Sun Nov 15 (Day 8), 8 PM: the week backward (short.build_rewind)
        "2026-11-17": {12: "made"},  # Tue Nov 17 (Day 10), noon: "1,000 comments built this" (short.build_made)
        "2026-11-22": {12: "countdown", 20: "rewind"},  # Sun Nov 22 (Day 15): the countdown, then the two weeks backward
        "2026-11-24": {12: "countdown"}}  # Tue Nov 24 (Day 17), noon: the countdown (the creature donut, by hand)


def kind(now: float) -> str:
    plan, s = PLAN.get(today(now)), slot(now)
    if isinstance(plan, dict) and s in plan:
        return plan[s]
    if isinstance(plan, str) and s == slots(now)[0]:
        return plan
    return DEFAULT_KINDS.get(s, "recap")


def recap_hours(at: int | None, now: float | None = None) -> int:
    ss = SLOTS_ET if now is None else slots(now)
    k = ss.index(at) if at in ss else 0
    return RECAP_HOURS if k == 0 else ss[k] - ss[k - 1]


INTROS = {"stranger": "every comment on this Short adds cells to a live Game of Life universe, and some change "
                      "how long it lives.",
          "countdown": "if nobody comments, it gets stuck in a loop, and 24 hours later it dies. Every comment "
                       "adds cells and can change that.",
          "flight": "this Short follows it across the universe until it hits something.",
          "made": "it started as 7 cells, and every comment since has added more.",
          "rewind": "Conway's Game of Life is a zero-player game: it plays itself out from wherever it starts. "
                    "This one has players: every comment adds cells. This Short rewinds all of it to the 7 cells "
                    "it started as, then shows the universe it would have been with zero players."}


def satisfying(kind: str) -> bool:
    """A Short drawn in 3D (lit blocks rising and sinking): tagged #satisfying, for the much
    bigger satisfying-simulation audience, not only people who know the Game of Life."""
    import short
    return {"countdown": short.COUNTDOWN_LOOK, "made": short.MADE_LOOK, "rewind": short.REWIND_LOOK}.get(kind) == "3d"


def snippet(world, day: int, count: int, mark: str, total: int | None = None, main: str | None = None,
            headline: str | None = None, kind: str = "flight", hours: int = RECAP_HOURS, evening: bool = False) -> dict:
    """The Short's title and description. The forecast in it is dated ("as of day 3"),
    so the description stays true after the forecast moves on."""
    u, G = world.universe, world.gen_seconds
    h, w = u.grid.shape
    f = world.forecast
    if u.phase == ALIVE and f and f.get("stuck_gen") is not None:
        fate = f"it's due to die {render._at(world.launch_time, f['stuck_gen'] + u.flatline_gens, G, '%a %b %d')} if nobody comments."
    elif u.phase == "FLATLINING":
        fate = f"it's stuck in a loop: it dies {render._at(world.launch_time, u.deadline_gen, G, '%a %I:%M %p ET')} unless a comment breaks it."
    elif u.phase == "CONTESTED" and f and f.get("death_gen") is not None:
        fate = f"a comment has broken its loop: it's due to die {render._at(world.launch_time, f['death_gen'], G, '%a %b %d')} if nobody comments."
    elif u.phase == "CONTESTED":
        fate = f"a comment has broken its loop: it lives if it's still changing {render._at(world.launch_time, u.deadline_gen, G, '%a %I:%M %p ET')}."
    else:
        fate = "it won't get stuck for weeks unless a comment changes that."
    countdown = f" The main video's title counts down live: https://youtu.be/{main}" if main else ""
    so_far = f" ({total:,} since it began)" if total is not None and total > count else ""
    sep = " " if headline and headline.endswith("?") else ": "  # "Can a zero-player game have players? Conway's ..."
    intro = f"{headline}{sep}{INTROS.get(kind, INTROS['flight'])}\n\n" if headline else ""
    desc = (f"{intro}Day {day} of universe {world.universe_no}, a live Conway's Game of Life: {count} comment{'s' * (count != 1)} in the last "
            f"{hours} hours{so_far}. As of day {day}, {fate}{countdown}\n\n"
            f"This Short is a replay: your comment lands in the live universe within minutes. Watch it happen on "
            f"the 24/7 live stream (type in its chat to play): {render.STREAM_URL}\n\n"
            f"Every comment adds cells (up to 3 moves per person every 2 minutes): glider x,y · block x,y · rpent x,y · acorn x,y · "
            f"or just say anything (x 0–{w - 1}, y 0–{h - 1}, from the top-left). Add black to a pattern to erase "
            f"instead: glider x,y black. If it gets stuck in a loop "
            f"and nobody saves it within 24 hours, this Short goes private for good.\n\n"
            f"Rewind every move: {LIVE}\nOpen source: github.com/davidackerman/still-life\n\n"
            f"{'#satisfying #simulation ' if satisfying(kind) else ''}#ConwaysGameOfLife #GameOfLife\n\n({mark})")
    when = f"Day {day}, evening" if evening else f"Day {day}"
    title = f"{headline or 'This Short dies if nobody comments'} · Universe {world.universe_no}, {when} #GameOfLife"
    if headline and kind in ("stranger", "countdown", "made", "rewind"):  # for strangers: what happened, not the channel's day count
        title = f"{headline} {'#satisfying ' if satisfying(kind) else ''}#GameOfLife"
    return {"title": title,
            "description": desc,
            "tags": ["game of life", "conway's game of life", "cellular automata", "glider", "simulation",
                     "interactive", "live", "emergence"] + (["satisfying", "satisfying simulation", "3d"] if satisfying(kind) else []),
            "categoryId": "28", "defaultLanguage": "en"}


PLACEHOLDER = "This Short is alive. Latest changes to the universe will appear here in a few minutes."


def first_status(world, now: float) -> str:
    """A new Short's status comment, already saying what the bot's rewrites will (render.pinned_text, as
    engine.tick writes it, less the leaderboard: its names cost reads). The placeholder only if that fails:
    the first rewrite can wait hours when the day's quota is tight (Nov 25: 8 PM to ~2 AM)."""
    try:
        import engine
        u, f, G = world.universe, world.forecast, world.gen_seconds
        status = render.pinned_status(u, G, f and f["stuck_gen"], f and engine.FORECAST_GENS)
        recent = [render.with_time(line, world.launch_time, G) for line in world.recent or []]
        link = os.environ.get("PINNED_LINK", "true").strip().lower() in ("1", "true", "yes", "on")  # as tick's
        flags = engine.flags_from_env(os.environ)
        paste = None
        if "save_move" in flags and u.phase != DIED:  # (savemove.py, as engine.tick)
            import savemove
            if not savemove.fresh(world.save_move, u, now):
                world.save_move = savemove.search(u, f, now)
            paste = savemove.line(world.save_move, u, now, world.launch_time, G)
            if paste:
                savemove.remember(world.offers, world.save_move, now)
        return render.pinned_text(status, recent, world.pinned_suggest, link, main=False,
                                  stamp=render.clock(now, date=False),
                                  counts=engine.comment_counts(world, u.generation), paste=paste,
                                  act_first="pinned_order" in flags,
                                  goal=render.goal_line(now, u) if "goal_2027" in flags else None)
    except Exception:  # noqa: BLE001 - the placeholder, as before (still a status comment: it has a marker)
        return PLACEHOLDER


def maybe_post(world, store, yt, now: float, mode: str, render_short=None, out: str | None = None) -> list[dict]:
    """Post today's Short if it's due. Returns events (already saved)."""
    if mode not in ("dry", "live") or not due(world, now):
        return []
    import short
    out = out or OUT
    render_short = render_short or short.render_video
    day = day_number(world)
    at = slot(now)
    evening = at != slots(now)[0]
    hours = recap_hours(at, now)
    since = max(0, world.universe.generation - hours * 3600 // world.gen_seconds)
    from store import LOG, read_log
    # every comment read, counted or skipped: the same count as the status comments and the stream
    import engine
    entries = read_log(store.path(LOG))
    count = sum(e.get("comments_new", 0) for e in entries if e["type"] == "tick" and e["gen_end"] > since)
    seen = engine.comment_counts(world, world.universe.generation)
    total = seen[0] if seen else sum(1 for e in entries if e["type"] == "injection")
    headline, what = None, kind(now)
    if what == "flight":
        trip = short.pick_flight(short.History(store.dir))
        if trip is not None:  # else no glider flew far enough: the usual recap
            headline = short.flight_title(trip)
    elif what == "rewind":
        headline = short.REWIND_TITLE
    elif what == "stranger":  # the period's biggest real save or kill; none moved it much: the recap
        move = short.opening_move(short.History(store.dir), since)
        headline = short.stranger_title(move, world.gen_seconds) if move else None
    elif what == "made":  # "1,000 comments built this simulation": always true (the count is rounded down)
        headline = short.made_title(short.History(store.dir))
    elif what == "countdown":  # how long it has; no loop in sight: the recap (no urgency to claim)
        hook = short.countdown(short.History(store.dir))
        headline = hook[1] if hook else None
    if headline:
        render_short(store.dir, out, since, kind=what)
    else:
        what = "recap"
        render_short(store.dir, out, since)
    mark = marker(world, day, at)
    name = f"Day {day} evening" if evening else f"Day {day}"
    record = {"date": today(now), "slot": at, "day": day}
    if mode == "dry":
        world.daily = {**record, "video": None, "dry": True}
        events = [{"type": "daily_short", "day": day, "slot": at, "dry_run": True,
                   "alert": f"📼 {name} Short rendered (dry run, not uploaded)",
                   "detail": "Watch it in this run's artifacts (Actions → the tick run → Artifacts → daily-short). "
                             "To post them, set the repository variable DAILY_SHORT to live."}]
        store.save(world, events)
        return events
    vid = yt.find_upload(mark) or yt.upload_video(out, snippet(world, day, count, mark, total, getattr(yt, "video_id", None),
                                                               headline, what, hours, evening),
                                                       notify=at in NOTIFY_SLOTS + EXTRA_SLOTS.get(today(now), ()))
    return _go_live(world, store, yt, now, vid, record, name, what, evening)


def _go_live(world, store, yt, now: float, vid: str, record: dict, name: str, what: str, evening: bool,
             extra: dict | None = None) -> list[dict]:
    """A slot's Short is up (posted now, or found by its marker): register it so its comments play, post its
    status comment (unless one was posted by hand), retitle the stream after the day's first slot. Returns events."""
    day, at = record["day"], record["slot"]
    extra = extra or {}
    if vid not in world.extra_videos:
        world.extra_videos.append(vid)
    world.video_names[vid] = f"the {name} Short"  # where its comments' moves came from, on the live page
    world.daily = {**record, "video": vid}
    events = [{"type": "daily_short", "day": day, "slot": at, "kind": what, "video": vid, **extra}]
    store.save(world, events)  # recorded before anything else can fail: never posted twice
    try:
        # a hand upload's status comment may be up already (posted right after the upload, so it could be pinned
        # at once): then not a second one; the bot reads that one as the Short's status comment and keeps it up
        if getattr(yt, "status_comment_on", None) and yt.status_comment_on(vid):
            tip = "Its status comment was posted by hand; the bot keeps that one up to date."
        else:
            yt.post_comment(vid, first_status(world, now))
            tip = "Its status comment is posted; the bot keeps it up to date."
    except Exception as e:  # noqa: BLE001 - the Short still counts without it
        tip = f"Posting its status comment failed ({e!r}); the bot will pick up one you post by hand."
    retitle = ""
    if not evening and hasattr(yt, "set_stream_title"):  # the 24/7 stream's title counts the days too
        import engine
        title = stream_title(world, day)
        if (world.alarm or {}).get("stream") == "set" and world.universe.phase == "FLATLINING":
            title = engine.alarm_texts(world)[1]  # the loop alarm's, while it is stuck (engine.loop_alarm_writes)
        try:  # critical: once a day, 51 units, past the reads' reserve (at 8 PM the budget left only ~7,600: it failed
            yt.set_stream_title(title, critical=True)  # every night, and each failure opened an issue)
        except Exception as e:  # noqa: BLE001 - only a title: noted in the log, never an alert on its own
            retitle = f" Retitling the live stream failed ({e!r})."
    event = {"type": "daily_short", "day": day, "slot": at, "kind": what, "video": vid, "posted": True, **extra}
    if retitle:
        event["note"] = retitle.strip()
    if LIVE_ALERTS or "failed" in tip:  # an issue (so an email) per Short only when asked for, or when its status comment failed
        event["alert"] = f"📼 {name} Short is live: https://youtube.com/shorts/{vid}"
        event["detail"] = (f"Its comments now feed the universe. {tip}\n\nOptional, in Studio (the API can't): "
                           "set its Related video to the live stream (more of its viewers play there than "
                           "anywhere else), pin its status comment, and pick its thumbnail frame.")
    events = [event]
    store.save(world, events)
    return events


def next_slot(now: float) -> tuple[int, float] | None:
    """Today's next slot not begun yet: (its New York hour, when it begins), or None."""
    d = dt.datetime.fromtimestamp(now, ET)
    for s_ in slots(now):
        start = d.replace(hour=s_, minute=0, second=0, microsecond=0).timestamp()
        if start > now:
            return s_, start
    return None


def adopt_early(world, store, yt, now: float, mode: str) -> list[dict]:
    """A Short uploaded by hand ahead of its slot (with that slot's marker in its description) is adopted as
    soon as a run finds it, not at the slot: its comments play from then on, its status comment goes up (unless
    one was posted by hand), and the slot run then has nothing to do. Looked for every EARLY_EVERY_S in the
    EARLY_HOURS before each slot (2 quota units a look). Returns events (already saved)."""
    if mode != "live" or world.universe.phase == DIED or not hasattr(yt, "find_upload"):
        return []
    nxt = next_slot(now)
    if nxt is None or nxt[1] - now > EARLY_HOURS * 3600:
        return []
    at, start = nxt
    last = world.daily or {}
    if (last.get("date") or "", last.get("slot") or 0) >= (today(now), at):  # that slot is done already
        return []
    if now - float(last.get("early_look") or 0) < EARLY_EVERY_S:
        return []
    world.daily = {**last, "early_look": now}  # the slot fields untouched: due() reads only those
    # the day number the slot run would use (a hand upload carries the slot's marker, made for that moment)
    day = int((world.universe.generation + (start - now) / world.gen_seconds) * world.gen_seconds // 86400) + 1
    vid = yt.find_upload(marker(world, day, at))
    if not vid:
        store.save(world, [])  # only the time of the look
        return []
    evening = at != slots(now)[0]
    name = f"Day {day} evening" if evening else f"Day {day}"
    record = {"date": today(now), "slot": at, "day": day}
    return _go_live(world, store, yt, now, vid, record, name, "hand", evening, extra={"early": True})

