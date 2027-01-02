"""One run of the universe: comments in, simulation forward, display out.

Shared by simulate.py (fake YouTube, fake clock) and tick.py (real YouTube,
state on disk). Pure apart from the `yt` object it is handed.

`yt` must provide:
    fetch_comments(since: float, watch: list[str], now: float) -> list[admission.Comment]
        comments and replies published after `since` on every configured video,
        plus the threads of the comment IDs in `watch` (the status comments)
    set_title(title: str, grid_text: str) -> None   grid_text is used only if the
                                                     client has the description grid on
    set_thumbnail(path: str | None) -> None
Display calls may raise. A failure is logged, backed off, and retried on a later
run; it never touches the simulation, which has already advanced by then. An
exception with `.skip = True` (e.g. over the quota budget) is a skip, not a
failure: no backoff, retried next run.

Logged events hold game data only (see admission.py for the data policy).
"""

from __future__ import annotations

import copy
import json
from collections import Counter
from dataclasses import dataclass, field

import admission
import commands
import render
import replies
import savemove
from universe import ALIVE, CONTESTED, DIED, FLATLINING, GEN_SECONDS, Universe, move_input, target_generation

# Writes cost 50 units each and are most of the daily quota, so they are paced by
# the clock, not by how often the bot runs.
TITLE_MIN_INTERVAL_S = 3 * 3600  # while ALIVE (the countdown is days long); 1 h until 2026-12-06 (the quota goes to
# reading comments more often), 45 min until 2026-11-12
TITLE_CRISIS_INTERVAL_S = 30 * 60  # stuck in a loop or contested: hours matter (15 min until 2026-12-11: ~4,900 units a crisis day)
PINNED_MIN_INTERVAL_S = 60 * 60  # the main video's status comment, and the newest Short's (45 min until 2026-11-12)
PINNED_EXTRA_MIN_INTERVAL_S = 3 * 3600  # the second-newest Short's
PINNED_OLD_EXTRA_MIN_INTERVAL_S = 12 * 3600  # ... and on older ones
VIEWS_EVERY_S = 15 * 60  # the videos' view counts are read at most this often (1 unit), while a rewrite is due
# a Short's status comment waits for this many new views since it was last written (the main video's: any). A Short
# gets nearly all its views in its first ~5 hours: after that its comment is rarely read, and each rewrite is 50 units
# (2026-11-18: 38 of the day's 41 rewrites, 1,900 units, were on Shorts; spent on reading the chat more often instead)
PINNED_SHORT_NEW_VIEWS = 25
PINNED_RESTAMP_S = 0  # off since 2026-11-12 (was 3 h, 8 x 50 units/day: now spent reading the chat more often)
# A changed countdown headline refreshes the thumbnail, but YouTube rate-limits
# thumbnail uploads (HTTP 429 uploadRateLimitExceeded after a handful in a day),
# so no more often than the regular 3-hour refresh. Phase changes stay immediate.
THUMB_HEADLINE_MIN_S = 4 * 3600
RECENT_MAX = 8
BURST_LINES = 3  # more comments than this in one run share a single "Latest moves" line
FORECAST_GENS = 30000  # how far ahead the title's "if nobody comments" forecast looks (~42 days)
THUMB_INTERVAL_S = 24 * 3600  # (and on each new headline) YouTube 429s after ~9/day per channel; 8 h until 2026-12-06
# (the quota goes to reading comments more often), 4 h until 2026-11-18
BACKOFF_BASE_S = 15 * 60
BACKOFF_MAX_S = 24 * 3600
# The loop alarm (LOOP_ALARM): when it gets stuck in a loop, say so at once, everywhere people look
ALARM_SHORTS = 5  # the newest Shorts whose status comments are rewritten at once (and the main video's)
OFFER_SHORTS = 2  # the newest Shorts whose suggested move is replaced as soon as it stops helping (and the main video's)
OFFER_FIXES = 30  # ... at most this many rewrites a day (50 quota units each)
ALARM_DIP = 300  # the alarm's few writes (at most ~9: ~460 units a loop) may dip this far into the reads' reserve


@dataclass
class World:
    universe: Universe
    launch_time: float
    seed: str = "acorn"
    gen_seconds: int = GEN_SECONDS
    key: bytes = b""  # secret for keyed hashes; never persisted
    admission: admission.Admission = field(default_factory=admission.Admission)
    runs: int = 0  # in-memory counter for simulate.py; not persisted
    last_title: str | None = None
    last_title_at: float | None = None
    last_thumb_at: float | None = None
    last_thumb_phase: str | None = None
    highlight: set = field(default_factory=set)  # cells injected since the last thumbnail
    forecast: dict | None = None  # display only: {"key", "stuck_gen", "horizon"}
    recent: list | None = None  # latest event lines for the pinned comment (game data only)
    recent_by: list = field(default_factory=list)  # who made each recent line: keyed author ("chat:" + it), or None
    # The owner's own status comment on each video, by video index ("0" = main):
    # {"id": comment id, "text": HMAC of the last text set (it can name players), "at": when}
    pinned: dict = field(default_factory=dict)
    pinned_core: str | None = None  # the comment without the suggestion; a change re-picks the suggestion
    pinned_suggest: str | None = None
    save_move: dict | None = None  # the last tested move to paste (savemove.py): game data only
    # Suggested moves people were shown (savemove.remember): {"shown": [{"move", "key", "until", "at"}], "day", "fixes":
    # status comments rewritten that day because their suggestion stopped helping}. Game data only.
    offers: dict = field(default_factory=dict)
    # The loop alarm, once per loop: {"deadline": its deadline_gen, "at", "pinned": status comments still to
    # rewrite, "chat": posted, "title": the main title set, "stream": None | "set" | "none" | "restored"}
    alarm: dict | None = None
    goal_2027: bool = False  # GOAL_2027 is on: the live page shows the goal line too (docs/index.html)
    contest_by: dict | None = None  # the comment that broke the current loop: {"gen", "command"}
    saves: int = 0  # times comments saved it from a countdown (shown in the title)
    effects_backfilled: bool = False  # past comments' effects on its lifespan have been logged
    migrations: list = field(default_factory=list)  # one-off fixes already applied, by name
    last_thumb_headline: str | None = None
    backoff: dict = field(default_factory=dict)  # op -> {"until": t, "failures": n}
    last_changer: dict | None = None  # keyed ids of the last board-changing comment
    quota: dict = field(default_factory=dict)  # owned by youtube.Quota
    reply_counts: dict = field(default_factory=dict)  # owned by youtube.YouTube (keyed thread -> [n, t])
    chat: dict = field(default_factory=dict)  # owned by youtube.YouTube: the live stream's chat and where we are in it
    # The leaderboard: keyed author -> [generations of life their moves gave (+) or
    # took (-), moves counted]. HMAC'd ids only; names are looked up when shown.
    scores: dict = field(default_factory=dict)
    # The same for one game day (Day N, as the daily Shorts count them), and the
    # day before as "prev": {"day", "whole" (counted from the day's start), "scores"}.
    day_scores: dict = field(default_factory=dict)
    # How many people have played in all (len(scores)) by the end of each game day: {"3": 111, ...}.
    # A count only: no ids. Days 1-2 aren't known (scores were first kept on day 3).
    people_days: dict = field(default_factory=dict)
    # Every comment and chat message read, counted or skipped (over the per-person
    # limit, or after death): {"total": n, "day": game day of the latest, "today": n}
    comments_seen: dict = field(default_factory=dict)
    # Succession (death.py): which universe this is, the video hosting it (None =
    # the VIDEO_ID secret, universe #1), videos of dead universes never to be
    # driven again, the death sequence's progress, and videos still to make private.
    universe_no: int = 1
    video_id: str | None = None
    retired: list = field(default_factory=list)
    extra_videos: list = field(default_factory=list)  # Shorts the bot posted (daily.py); comments play
    # what to call each of our videos where a move came from ("the Day 5 Short"); our own videos, no one's data
    video_names: dict = field(default_factory=dict)
    extra_read: dict = field(default_factory=dict)  # video id -> when its comments were last read
    comments_read_at: float = 0.0  # when the videos' comments were last read (the chat is read every run)
    views: dict = field(default_factory=dict)  # {"at": when, "counts": {slot: views}}: the last read of view counts
    daily: dict = field(default_factory=dict)  # the latest daily Short: {"date", "slot", "day", "video"}
    # Replies to moves (replies.py): today's counts, moves waiting for one, and what was replied to (keyed ids)
    replies: dict = field(default_factory=dict)
    death: dict | None = None
    retire_pending: list = field(default_factory=list)

    @property
    def pinned_id(self) -> str | None:  # the main video's status comment
        return (self.pinned.get("0") or {}).get("id")

    def to_state(self) -> tuple[dict, bytes]:
        u, history = self.universe.to_state()
        return ({
            "config": {"launch_time": self.launch_time, "seed": self.seed, "gen_seconds": self.gen_seconds,
                       "universe": self.universe_no, "video_id": self.video_id, "retired": self.retired,
                       "extra_videos": self.extra_videos},
            "universe": u,
            "admission": self.admission.to_dict(),
            "display": {"last_title": self.last_title, "last_title_at": self.last_title_at,
                        "last_thumb_at": self.last_thumb_at, "last_thumb_phase": self.last_thumb_phase,
                        "highlight": sorted(list(c) for c in self.highlight), "backoff": self.backoff,
                        "forecast": self.forecast, "recent": self.recent, "recent_by": self.recent_by, "pinned": self.pinned,
                        "pinned_core": self.pinned_core, "pinned_suggest": self.pinned_suggest,
                        **({"save_move": self.save_move} if self.save_move else {}),
                        **({"offers": self.offers} if self.offers else {}),
                        **({"alarm": self.alarm} if self.alarm else {}),
                        **({"goal_2027": True} if self.goal_2027 else {}),
                        "contest_by": self.contest_by, "last_thumb_headline": self.last_thumb_headline,
                        "saves": self.saves, "effects_backfilled": self.effects_backfilled,
                        "migrations": self.migrations},
            "last_changer": self.last_changer,
            "quota": self.quota,
            "reply_counts": dict(sorted(self.reply_counts.items())),
            "chat": self.chat,
            "scores": dict(sorted(self.scores.items())),
            "day_scores": self.day_scores,
            "people_days": dict(sorted(self.people_days.items(), key=lambda kv: int(kv[0]))),
            "comments_seen": self.comments_seen,
            "death": self.death,
            "retire_pending": self.retire_pending,
            "extra_read": dict(sorted(self.extra_read.items())),
            "video_names": dict(sorted(self.video_names.items())),
            "comments_read_at": self.comments_read_at,
            "views": self.views,
            "daily": self.daily,
            **({"replies": self.replies} if self.replies else {}),
        }, history)

    @classmethod
    def from_state(cls, d: dict, history: bytes, key: bytes) -> "World":
        disp = d["display"]
        pinned = disp.get("pinned")
        if pinned is None:  # state written before status comments on several videos
            pinned = ({"0": {"id": disp["pinned_id"], "text": disp.get("pinned_text"),
                             "at": disp.get("pinned_at")}} if disp.get("pinned_id") else {})
        return cls(
            universe=Universe.from_state(d["universe"], history),
            launch_time=d["config"]["launch_time"], seed=d["config"]["seed"],
            gen_seconds=d["config"]["gen_seconds"], key=key,
            admission=admission.Admission.from_dict(d["admission"]),
            last_title=disp["last_title"], last_title_at=disp["last_title_at"],
            last_thumb_at=disp["last_thumb_at"], last_thumb_phase=disp["last_thumb_phase"],
            highlight={tuple(c) for c in disp["highlight"]}, backoff=dict(disp["backoff"]),
            last_changer=d.get("last_changer"), quota=dict(d.get("quota", {})),
            forecast=disp.get("forecast"), recent=disp.get("recent"), recent_by=list(disp.get("recent_by") or []),
            pinned=pinned,
            reply_counts=dict(d.get("reply_counts", {})), chat=dict(d.get("chat") or {}),
            scores={a: list(s) for a, s in (d.get("scores") or {}).items()},
            day_scores=dict(d.get("day_scores") or {}),
            people_days=dict(d.get("people_days") or {}),
            comments_seen=dict(d.get("comments_seen") or {}),
            universe_no=d["config"].get("universe", 1), video_id=d["config"].get("video_id"),
            retired=list(d["config"].get("retired", [])), death=d.get("death"),
            extra_videos=list(d["config"].get("extra_videos", [])), extra_read=dict(d.get("extra_read", {})),
            video_names=dict(d.get("video_names") or {}),
            comments_read_at=float(d.get("comments_read_at") or 0.0), views=dict(d.get("views") or {}),
            daily=dict(d.get("daily") or {}),
            replies=dict(d.get("replies") or {}),
            retire_pending=list(d.get("retire_pending", [])),
            pinned_core=disp.get("pinned_core"), pinned_suggest=disp.get("pinned_suggest"),
            save_move=disp.get("save_move"), offers=dict(disp.get("offers") or {}), alarm=disp.get("alarm"), goal_2027=bool(disp.get("goal_2027")),
            contest_by=disp.get("contest_by"), last_thumb_headline=disp.get("last_thumb_headline"),
            saves=disp.get("saves", 0), effects_backfilled=disp.get("effects_backfilled", False),
            migrations=list(disp.get("migrations", [])),
        )


def refresh_forecast(world: World) -> dict | None:
    """When the universe gets stuck if nobody comments. Without comments the
    future is fixed, so this is recomputed only after an injection changes the
    board, a phase change, or when an empty forecast's horizon runs low."""
    u = world.universe
    if u.phase == CONTESTED:  # a comment broke the loop: how long it lasts now if nobody else comments
        key = [u.history_base, u.phase]
        f = world.forecast
        if f is None or f["key"] != key:
            death = u.forecast_death(FORECAST_GENS)
            world.forecast = {"key": key, "stuck_gen": None if death is None else death - u.flatline_gens,
                              "horizon": u.generation + FORECAST_GENS, "death_gen": death}
        return world.forecast
    if u.phase != ALIVE:
        world.forecast = None
        return None
    key = [u.history_base, u.phase]
    f = world.forecast
    stale = (f is None or f["key"] != key
             or (f["stuck_gen"] is None and u.generation > f["horizon"] - FORECAST_GENS // 2))
    if stale:
        world.forecast = {"key": key, "stuck_gen": u.forecast_stuck(FORECAST_GENS),
                          "horizon": u.generation + FORECAST_GENS}
    return world.forecast


def comment_effects(u: Universe, items: list[dict], before: int | None | bool = False) -> list[dict | None]:
    """What each injection in `items` does to the universe's lifespan, if nobody
    else comments: an "effect" event (when it would get stuck, before -> after)
    per board-changing injection, None otherwise. In a countdown too (FLATLINING,
    CONTESTED): "stuck" is then when it dies minus the 24 h countdown, so a comment
    that breaks the loop shows the time it added. Works on a copy.
    `before` is the current forecast if already known (False: compute it)."""
    if u.phase == DIED:
        return [None] * len(items)

    def stuck_of(v):
        if v.phase == ALIVE:
            return v.forecast_stuck(FORECAST_GENS)
        death = v.forecast_death(FORECAST_GENS)
        return None if death is None else death - v.flatline_gens
    if before is False:
        before = stuck_of(u)
    probe, out = copy.deepcopy(u), []
    for it in items:
        ev = probe.inject([it])[0]
        if not ev["changed"] or probe.phase == DIED:
            out.append(None)
            continue
        after = stuck_of(probe)
        out.append({"type": "effect", "gen": ev["gen"], "command": it["command"], "before": before,
                    "after": after, "horizon": FORECAST_GENS})
        before = after
    return out


def effects_from_log(entries: list[dict]) -> list[dict]:
    """comment_effects for every comment already in a log (run once, for comments
    that landed before effects were tracked)."""
    import life
    g = entries[0]
    shape = tuple(g["shape"])
    u = Universe(life.mask(life.centered(g["seed"], shape), shape), g["flatline_gens"])
    out, segment = [], []
    for e in entries[1:]:
        if e["type"] != "tick":
            segment.append(e)
            continue
        inj = [move_input(x) for x in segment if x["type"] == "injection"]
        if inj:
            out += [x for x in comment_effects(u, inj) if x]
            u.inject(inj)
        u.advance_to(e["gen_end"])
        segment = []
    return out


READMIT = "readmit-dropped-2026-11-09"
SCORES = "scores-backfilled-2026-11-10"
# people_days before it was kept, read off the repo's history of state.json (len(scores) at each day's end)
PEOPLE_BEFORE = {3: 111, 4: 141, 5: 170, 6: 198, 7: 209, 8: 248, 9: 273, 10: 309}
SCORE_MATCH_GENS = 60  # backfill: a move lands at most this long after its comment was posted (2 h)


def readmit_dropped(world: World, comments: list, logged: Counter, shape) -> int:
    """Once: comments dropped under the old one-per-hour rule count after all.
    A comment already handled ("seen") whose move was never applied (not in the
    log, not waiting in the queue) is forgotten, so admit() takes it as new.
    Within one command, the earliest comments are the ones that were applied.
    Random patches are unique to their comment, so those match exactly."""
    left = Counter(logged)
    for q in world.admission.queue:
        left[q["command"]] += 1
    forget = []
    for c in sorted(comments, key=lambda c: (c.epoch, c.id)):
        kid = admission.keyed(world.key, "comment", c.id)
        if kid not in world.admission.seen:
            continue
        desc = commands.parse(c.id, c.text, shape).desc
        if left[desc] > 0:
            left[desc] -= 1
        else:
            forget.append(kid)
    for kid in forget:
        del world.admission.seen[kid]
    return len(forget)


def effect_gens(eff: dict) -> int:
    """Generations of life one move gave (+) or took (-), if nobody else commented.
    No loop within the forecast counts as one at the forecast's horizon."""
    return render.effect_gain({**eff, "horizon": eff.get("horizon", FORECAST_GENS)})


def game_day(gen: int, gen_seconds: int) -> int:
    """Day N of the universe that generation `gen` is in (as the daily Shorts count)."""
    return int(gen * gen_seconds // 86400) + 1


def credit(world: World, author: str, eff: dict) -> None:
    """A move's effect on its author's score: all time, and for the day it landed in."""
    s = world.scores.setdefault(author, [0, 0])
    s[0] += effect_gens(eff)
    s[1] += 1
    day, d = game_day(eff["gen"], world.gen_seconds), world.day_scores
    if d.get("day") is None or day > d["day"]:  # a new day: today's board starts empty
        prev = {k: d[k] for k in ("day", "whole", "scores")} if d.get("day") == day - 1 else None
        world.day_scores = d = {"day": day, "whole": bool(d), "scores": {}, "prev": prev}
    rec = d if day == d["day"] else d.get("prev") if (d.get("prev") or {}).get("day") == day else None
    if rec is not None:  # (a late arrival from an older day is left out of the daily boards)
        t = rec["scores"].setdefault(author, [0, 0])
        t[0] += effect_gens(eff)
        t[1] += 1


def count_comments(world: World, n: int, gen: int) -> None:
    """`n` more comments read (counted or skipped), at generation `gen`."""
    m, day = world.comments_seen, game_day(gen, world.gen_seconds)
    if m.get("day") != day:
        m["day"], m["today"] = day, 0
    m["total"], m["today"] = m.get("total", 0) + n, m["today"] + n


def comment_counts(world: World, gen: int) -> tuple[int, int] | None:
    """(comments so far, comments today) at `gen`, or None if not counted."""
    m = world.comments_seen
    if "total" not in m:
        return None
    return m["total"], m["today"] if m.get("day") == game_day(gen, world.gen_seconds) else 0


def board_scores(world: World, gen: int) -> tuple[list, list, str]:
    """The leaderboard (savers, killers) and what it covers: today's, else
    yesterday's, from a day counted from its start; else all time."""
    today, d = game_day(gen, world.gen_seconds), world.day_scores
    for rec in (d, d.get("prev")):
        if rec and rec.get("whole") and rec["day"] in (today, today - 1):
            up, down = render.leaders(rec["scores"])
            if up or down:
                start = (rec["day"] - 1) * 86400 // world.gen_seconds
                weekday = render._at(world.launch_time, start, world.gen_seconds, "%a")
                return up, down, f"{'today' if rec['day'] == today else 'yesterday'} ({weekday}, Day {rec['day']})"
    up, down = render.leaders(world.scores)
    return up, down, "(all time)"


def backfill_scores(world: World, comments: list, entries: list[dict], shape) -> int:
    """Once: credit the moves made before scores were kept. The log has no authors
    (by design), so each comment is matched to its move: the same command, landing
    at or soon after the generation it was posted in, earliest first. Returns the
    number of moves credited. Live-chat moves from before can't be matched (the
    chat's history is not kept), so they start counting from now."""
    effects: dict = {}
    landed: dict = {}
    for e in entries:
        if e["type"] == "effect":
            effects.setdefault((e["gen"], e["command"]), e)
        elif e["type"] == "injection":
            landed.setdefault(e["command"], []).append(e["gen"])
    n = 0
    for c in sorted(comments, key=lambda c: (c.epoch, c.id)):
        desc = commands.parse(c.id, c.text, shape).desc
        posted = target_generation(c.epoch, world.launch_time, world.gen_seconds)
        gens = landed.get(desc, [])
        hit = next((g for g in gens if posted <= g <= posted + SCORE_MATCH_GENS), None)
        if hit is None:
            continue
        gens.remove(hit)
        if (hit, desc) in effects:
            credit(world, admission.keyed(world.key, "author", c.author), effects[(hit, desc)])
            n += 1
    return n


def lookup_names(world: World, yt, comments: list, now: float, events: list[dict], wanted: set) -> dict:
    """Display names for the keyed authors in `wanted`, looked up now and never
    stored: from this run's comments and chat, else from one read of every comment
    since launch (~4 units), then of the live chat's history (5 units)."""
    names: dict = {}

    def learn(cs):
        for c in cs:
            if c.name:
                names[admission.keyed(world.key, "author", c.author)] = c.name
    learn(comments)
    reads = [("comments", lambda: yt.fetch_comments(world.launch_time, watch=[p["id"] for p in world.pinned.values()],
                                                  now=now))]
    if hasattr(yt, "chat_history"):
        reads.append(("chat", yt.chat_history))  # chat messages are handed over once: re-read its history
    for what, read in reads:
        if all(a in names for a in wanted):
            break
        try:
            learn(read())
        except Exception as e:  # noqa: BLE001 - unnamed for now
            if not getattr(e, "skip", False):
                events.append({"type": "youtube_error", "op": f"lookup_names_{what}", "error": repr(e)[:500]})
    return names


def flags_from_env(env) -> frozenset:
    """The features that are off unless the owner turns them on (repository variables, passed in by
    tick.yml): REPLIES off | comments | chat | on (replies.py), SAVE_MOVE (savemove.py), PINNED_ORDER
    (what to type before the move log in the status comments: render.pinned_text's act_first), LOOP_ALARM
    (alarm_now), GOAL_2027 (render.goal_line), SKIP_WASTED_LOOKUPS (no names lookup for a status comment
    that can't be written this run). QUIET_CHAT_POLL is the YouTube client's (tick.make_yt)."""
    get = lambda name: (env.get(name) or "off").strip().lower()  # noqa: E731
    flags = set()
    if get("REPLIES") in ("comments", "on", "true", "both"):
        flags.add("reply_comments")
    if get("REPLIES") in ("chat", "on", "true", "both"):
        flags.add("reply_chat")
    for name, flag in (("SAVE_MOVE", "save_move"), ("PINNED_ORDER", "pinned_order"), ("LOOP_ALARM", "loop_alarm"),
                       ("GOAL_2027", "goal_2027"), ("SKIP_WASTED_LOOKUPS", "lookup_guard")):
        if get(name) in ("1", "on", "true", "yes"):
            flags.add(flag)
    return frozenset(flags)


def alarm_texts(world: World) -> tuple[str, str]:
    """(the live chat's message, the live stream's title) while it is stuck in a loop."""
    u = world.universe
    when = render.when_at(world.launch_time, u.deadline_gen, world.gen_seconds, u.generation)
    return (f"STUCK in a loop: it dies {when} unless someone types a move. Type anything to break it.",
            f"STUCK IN A LOOP · dies {when} unless someone types · Game of Life 24/7")


def alarm_now(world: World, now: float, events: list[dict]) -> dict | None:
    """The loop alarm's record while it is stuck in a loop, None otherwise. It fires once per loop (a loop
    is its deadline: falling back into the same loop is not a new one): the status comments on the main
    video and the newest ALARM_SHORTS Shorts are rewritten at once, the live chat is told, and the main
    title (already the countdown) and the stream's title say so, all within ALARM_DIP of the reads' reserve."""
    u, a = world.universe, world.alarm
    if u.phase != FLATLINING:
        return None
    if not a or a.get("deadline") != u.deadline_gen:
        extras = sorted((k for k in world.pinned if k != "0"), key=int)
        world.alarm = a = {"deadline": u.deadline_gen, "at": now, "pinned": (["0"] if "0" in world.pinned else [])
                           + extras[-ALARM_SHORTS:], "chat": False, "title": False, "stream": None}
        events.append({"type": "display", "what": "loop_alarm", "gen": u.generation, "deadline_gen": u.deadline_gen})
    return a


def is_status(c, known: set) -> bool:
    """The owner's status comment on a video (by its id once known, or its marker): not a move.
    Replies never count as status comments."""
    return c.id in known or (c.by_owner and not c.reply and any(
        m.lower() in c.text.lower() for m in render.PINNED_MARKERS))


def is_bot_reply(c) -> bool:
    """One of the bot's own replies to a move (replies.py): never a move itself, though it names one."""
    return c.by_owner and c.reply and c.text.lstrip().startswith(render.REPLY_MARK)


def _display(world: World, op: str, now: float, call, events: list[dict]) -> bool:
    """Run one display call with backoff. Returns True on success."""
    b = world.backoff.get(op)
    if b and now < b["until"]:
        return False
    try:
        call()
    except Exception as e:  # noqa: BLE001 - display errors must not stop the run
        if getattr(e, "skip", False):
            events.append({"type": "display_skipped", "op": op, "reason": str(e)})
            return False
        failures = (b["failures"] if b else 0) + 1
        until = now + min(BACKOFF_MAX_S, BACKOFF_BASE_S * 2 ** (failures - 1))
        world.backoff[op] = {"until": until, "failures": failures}
        events.append({"type": "youtube_error", "op": op, "error": repr(e)[:500], "retry_after": until})
        return False
    world.backoff.pop(op, None)
    return True


def outdated_offers(world: World, extras: list[str], now: float, quota=None) -> set:
    """The status comments (the main video's and the newest Shorts') whose suggested move no longer adds time,
    because another move changed the board since it was tested and its deadline hasn't passed: to rewrite now
    (Jan 1: a viewer pasted a suggestion eight minutes after another comment had landed, and it cost the world a
    day). Each suggestion is tested once per board; at most OFFER_FIXES rewrites a day."""
    u, offers = world.universe, world.offers
    day = replies._day(now)
    if offers.get("day") != day:
        offers.update(day=day, fixes=0)
    if u.phase == DIED:
        return set()
    key, out, tested = [u.history_base, u.phase], set(), {}
    for v in ["0", *reversed(extras[-OFFER_SHORTS:])]:
        slot = world.pinned.get(v) or {}
        offer = slot.get("offer")
        if not offer or offer["until"] <= u.generation:
            continue
        if offer["key"] != key and not offer.get("bad"):
            move = (offer["move"], offer["until"])
            if move not in tested:
                tested[move] = savemove.still_helps(u, world.forecast, *move)
            offer["key"], offer["bad"] = key, not tested[move]  # (a bad one stays so until it is rewritten)
        room = quota is None or quota.budget - quota.used >= 50 * (len(out) + 1) + replies.REPLY_HEADROOM
        if offer.get("bad") and room and offers["fixes"] + len(out) < OFFER_FIXES:
            out.add(v)
    return out


def loop_alarm_writes(world: World, alarm: dict | None, now: float, yt, events: list[dict]) -> None:
    """The loop alarm's message in the live chat (once per loop) and the live stream's title (while it is
    stuck; the usual title again once the loop is broken). Nothing is live: nothing to do."""
    u = world.universe
    if alarm:
        chat, stream = alarm_texts(world)
        if not alarm["chat"] and hasattr(yt, "insert_chat_message"):
            sent = {}
            if _display(world, "alarm_chat", now, lambda: sent.setdefault(
                    "id", yt.insert_chat_message(chat, headroom=-ALARM_DIP)), events) and sent.get("id"):
                alarm["chat"] = True
                events.append({"type": "display", "what": "alarm_chat", "gen": u.generation})
        if alarm.get("stream") in (None, "restored") and hasattr(yt, "set_stream_title"):
            got = {}
            if _display(world, "alarm_stream_title", now, lambda: got.setdefault(
                    "id", yt.set_stream_title(stream, headroom=-ALARM_DIP)), events):
                alarm["stream"] = "set" if got.get("id") else "none"
                events.append({"type": "display", "what": "stream_title", "title": stream, "live": bool(got.get("id"))})
    elif (world.alarm or {}).get("stream") == "set" and u.phase != DIED and hasattr(yt, "set_stream_title"):
        import daily  # the loop is broken: the stream's usual title again (non-critical: it can wait)
        usual = daily.stream_title(world, daily.day_number(world))
        if _display(world, "alarm_stream_title", now, lambda: yt.set_stream_title(usual), events):
            world.alarm["stream"] = "restored"
            events.append({"type": "display", "what": "stream_title", "title": usual})


def tick(world: World, now: float, yt, thumb_path: str | None = None, force_thumbnail: bool = False,
         pinned_link: bool = True, force_pinned: bool = False, logged: Counter | None = None,
         log_entries: list[dict] | None = None, flags=frozenset()) -> list[dict]:
    """Advance the world to wall-clock `now`. Returns the run's log events.

    Order: fetch + admit comments -> apply up to MAX_PER_RUN injections at the
    current generation -> step to the target generation -> update display.
    A final "tick" event is added only if something happened, so running
    twice at the same moment logs nothing the second time.
    """
    u = world.universe
    world.runs += 1
    run_at = round(now, 3)
    gen_start = u.generation
    events: list[dict] = []

    # 1. comments (input). A fetch failure skips input for this run only.
    fetched, comments = True, []
    if getattr(yt, "comments_due", True):  # (tick.py reads the videos' comments every ~5 min, the chat every run)
        try:
            comments = yt.fetch_comments(now - admission.FETCH_WINDOW_S,
                                         watch=[p["id"] for p in world.pinned.values()], now=now)
        except Exception as e:  # noqa: BLE001
            comments, fetched = [], False
            events.append({"type": "youtube_error", "op": "fetch_comments", "error": repr(e)[:500]})
    if hasattr(yt, "fetch_chat"):  # the live stream's chat plays like comments
        try:
            comments = comments + yt.fetch_chat(now)
        except Exception as e:  # noqa: BLE001 - the comments still play
            events.append({"type": "youtube_error", "op": "fetch_chat", "error": repr(e)[:500]})
    # The owner's status comment on each video is not a move in the game: note
    # its ID, skip it. Replies never count as status comments.
    known = {p["id"] for p in world.pinned.values()}
    comments = [c for c in comments if not is_bot_reply(c)]  # the bot's replies to moves name the move

    def ours(c):
        return is_status(c, known)
    status = [c for c in comments if ours(c)]
    for v in sorted({c.video for c in status}):
        mine = [c for c in status if c.video == v]
        slot = world.pinned.get(str(v))
        if not slot or slot["id"] not in {c.id for c in mine}:
            world.pinned[str(v)] = {"id": max(mine, key=lambda c: (c.epoch, c.id)).id, "text": None, "at": None}
    comments = [c for c in comments if not ours(c)]
    if fetched and logged is not None and READMIT not in world.migrations and u.phase != DIED:
        n = readmit_dropped(world, comments, logged, u.grid.shape)
        world.migrations.append(READMIT)
        if n:
            events.append({"type": "readmitted", "count": n, "reason": "every comment counts now"})
    if fetched and log_entries is not None and SCORES not in world.migrations:  # see backfill_scores
        try:
            every = yt.fetch_comments(world.launch_time, watch=[p["id"] for p in world.pinned.values()], now=now)
        except Exception as e:  # noqa: BLE001 - try again next run
            events.append({"type": "youtube_error", "op": "backfill_scores", "error": repr(e)[:500]})
        else:
            n = backfill_scores(world, [c for c in every if not ours(c)], log_entries, u.grid.shape)
            world.migrations.append(SCORES)
            events.append({"type": "scores_backfilled", "moves": n})
    counts = admission.admit(world.admission, comments, now, world.key, dead=(u.phase == DIED),
                             shape=u.grid.shape, launch_time=world.launch_time, gen_seconds=world.gen_seconds)
    if counts["new"]:
        count_comments(world, counts["new"], target_generation(now, world.launch_time, world.gen_seconds))
    asked_chat = replies.note_asks(world, counts.pop("asks", []), now, flags)  # "help": answered at the end
    sim_from = len(events)

    # 2. simulation (authoritative)
    who: dict = {}  # id(injection event) -> its keyed author, or "chat"
    newcomers: set = set()  # authors whose first move ever landed this run (replies: they come first)
    landed_chat: list = []  # this run's chat moves, for its chat summary (replies.py; in memory only)
    if u.phase == DIED:
        dropped = admission.take_batch(world.admission, limit=len(world.admission.queue))
        if dropped:
            counts["rejected"]["universe_dead"] = counts["rejected"].get("universe_dead", 0) + len(dropped)
    else:
        target = target_generation(now, world.launch_time, world.gen_seconds)
        # Each comment lands at the generation it was posted in, or the one it
        # waits for (land_gen: scheduled, or its person's earlier moves filled
        # its own); never before where the last run stopped, in posting order.
        # Those for a generation still to come stay queued, out of this batch.
        start = u.generation
        wanted = lambda q: q.get("land_gen", target_generation(q["published_at"], world.launch_time,  # noqa: E731
                                                                world.gen_seconds))
        later = [q for q in world.admission.queue if wanted(q) > target]
        world.admission.queue = [q for q in world.admission.queue if wanted(q) <= target]
        batch = admission.take_batch(world.admission)
        world.admission.queue += later
        landing = sorted(((max(start, wanted(q)), n, q) for n, q in enumerate(batch)), key=lambda t: (t[0], t[1]))
        i = 0
        while i < len(landing):
            gen = landing[i][0]
            group = [q for g, _, q in landing[i:] if g == gen]
            i += len(group)
            events += u.advance_to(gen)
            if u.phase == DIED:  # it died before these were posted
                counts["rejected"]["universe_dead"] = counts["rejected"].get("universe_dead", 0) + len(group)
                continue
            vids = getattr(yt, "videos", None) or []
            via = lambda q: "chat" if q.get("chat") else (  # noqa: E731 - where the move came from
                vids[q["video"]] if isinstance(q.get("video"), int) and 0 <= q["video"] < len(vids) else None)
            items = [{"command": q["command"], "cells": q["cells"], "run_at": run_at, **({"via": via(q)} if via(q) else {}),
                      **({"color": q["color"]} if q.get("color") else {}),  # paint: only its look
                      **({"erase": True} if q.get("erase") else {})} for q in group]  # "black": its cells die
            f = world.forecast
            known = f["stuck_gen"] if f and f["key"] == [u.history_base, u.phase] else False
            effects = comment_effects(u, items, known)
            firsts = []
            for q, eff in zip(group, effects):  # the leaderboard
                firsts.append(q["author"] not in world.scores and q["author"] not in newcomers)
                if firsts[-1]:
                    newcomers.add(q["author"])
                if eff:
                    credit(world, q["author"], eff)
            base = u.history_base
            inj_events = u.inject(items)
            if flags & {"reply_comments", "reply_chat"}:  # to tell them what it did (replies.py)
                for n, (q, ev, eff, first) in enumerate(
                        zip(group, [e for e in inj_events if e["type"] == "injection"], effects, firsts)):
                    # (after another in the same generation: the board had changed)
                    replies.note(world, q, ev, eff, first, now, flags, landed_chat, base if n == 0 else None)
            for q, ev in zip(group, [e for e in inj_events if e["type"] == "injection"]):
                who[id(ev)] = ("chat:" if q.get("chat") else "") + q["author"]
                if ev["changed"]:
                    world.last_changer = {"comment": q["comment"], "author": q["author"],
                                          "gen": ev["gen"], "command": render.move_text(q)}
            k = 0
            for ev in inj_events:  # each comment's effect follows it in the log
                events.append(ev)
                if ev["type"] == "injection":
                    if effects[k]:
                        events.append(effects[k])
                    k += 1
            done = [e for e in effects if e]
            if done and u.phase in (ALIVE, CONTESTED):  # the last effect's forecast is the new forecast
                after = done[-1]["after"]
                world.forecast = {"key": [u.history_base, u.phase], "stuck_gen": after,
                                  "horizon": u.generation + FORECAST_GENS}
                if u.phase == CONTESTED:
                    world.forecast["death_gen"] = None if after is None else after + u.flatline_gens
            world.highlight.update(tuple(c) for q in group if not q.get("erase") for c in q["cells"])  # new life only
        events += u.advance_to(target)

    if world.recent is None:
        world.recent = []
    world.recent_by = (world.recent_by + [None] * len(world.recent))[:len(world.recent)]
    last_cmd = None
    sim = events[sim_from:]
    injs = [e for e in sim if e["type"] == "injection"]
    effs = [e for e in sim if e["type"] == "effect"]
    burst = len(injs) > BURST_LINES  # many comments in one run: one summary line, not a wall of them
    for i, ev in enumerate(sim):
        if ev["type"] == "injection" and ev["changed"]:
            last_cmd = (ev["gen"], ev["command"])
        if ev["type"] == "phase" and ev["reason"] == "injection" and last_cmd:
            world.contest_by = {"gen": last_cmd[0], "command": last_cmd[1]}
        if ev["type"] == "phase" and ev["reason"] == "survived_deadline":
            world.saves += 1
        if ev["type"] == "phase" and ev["reason"] == "survived_deadline" and world.contest_by:
            line = (f"🫀 gen {ev['gen']:,}: SAVED, thanks to {world.contest_by['command']} "
                    f"(gen {world.contest_by['gen']:,})")
        elif burst and ev["type"] == "injection":
            line = None
            if ev is injs[0]:
                line = f"gen {ev['gen']:,}: {len(injs)} comments"
                if effs:
                    line += render.effect_suffix({**effs[0], "after": effs[-1]["after"]}, u.flatline_gens,
                                                 world.gen_seconds)
        else:
            line = render.event_line(ev)
        if line and not burst and ev["type"] == "injection" and i + 1 < len(sim) and sim[i + 1]["type"] == "effect":
            line += render.effect_suffix(sim[i + 1], u.flatline_gens, world.gen_seconds)
        if ev["type"] == "phase" and ev["to"] in (ALIVE, DIED):
            world.contest_by = None
        if line:
            world.recent = ([line] + world.recent)[:RECENT_MAX]
            mover = who.get(id(ev)) if ev["type"] == "injection" and not burst else None
            world.recent_by = ([mover] + world.recent_by)[:RECENT_MAX]

    # 3. display (best effort)
    f = refresh_forecast(world)
    alarm = alarm_now(world, now, events) if "loop_alarm" in flags else None
    title = render.title(u, world.gen_seconds, f and f["stuck_gen"], f and FORECAST_GENS, world.saves)
    title_gap = TITLE_MIN_INTERVAL_S if u.phase == ALIVE else TITLE_CRISIS_INTERVAL_S
    title_due = world.last_title_at is None or now - world.last_title_at >= title_gap
    rush_title = bool(alarm) and not alarm["title"]  # the alarm's: at once, even within 15 minutes of the last
    if title != world.last_title and (title_due or rush_title):
        kw = {"headroom": -ALARM_DIP} if rush_title else {}
        if _display(world, "set_title", now, lambda: yt.set_title(title, render.braille(u.grid), **kw), events):
            world.last_title, world.last_title_at = title, now
            events.append({"type": "display", "what": "title", "title": title})
    if rush_title and world.last_title == title:
        alarm["title"] = True
    if "loop_alarm" in flags:
        loop_alarm_writes(world, alarm, now, yt, events)

    # Refresh every 4 h and immediately on a phase change; a dead universe never
    # changes again, so after the DIED thumbnail there is nothing to refresh.
    periodic = world.last_thumb_at is None or now - world.last_thumb_at >= THUMB_INTERVAL_S
    big, _ = render.headline(u, world.gen_seconds, f and f["stuck_gen"], f and FORECAST_GENS, world.launch_time)
    moved = (big != world.last_thumb_headline and world.last_thumb_at is not None
             and now - world.last_thumb_at >= THUMB_HEADLINE_MIN_S)
    if force_thumbnail or u.phase != world.last_thumb_phase or (periodic and u.phase != DIED) or moved:
        def upload():
            if thumb_path:
                render.thumbnail(u, thumb_path, world.highlight, world.gen_seconds,
                                 f and f["stuck_gen"], f and FORECAST_GENS, world.launch_time)
            yt.set_thumbnail(thumb_path)
        if _display(world, "set_thumbnail", now, upload, events):
            world.last_thumb_at, world.last_thumb_phase, world.last_thumb_headline = now, u.phase, big
            world.highlight = set()
            events.append({"type": "display", "what": "thumbnail", "gen": u.generation, "phase": u.phase})

    status_line = render.pinned_status(u, world.gen_seconds, f and f["stuck_gen"], f and FORECAST_GENS)
    world.goal_2027 = "goal_2027" in flags
    goal = render.goal_line(now, u) if world.goal_2027 else None  # (its count changes daily: in the basis)
    core = render.pinned_text(status_line, world.recent, None, pinned_link)
    if core != world.pinned_core:  # something real changed: re-pick the suggested move too
        world.pinned_core = core
        world.pinned_suggest = render.suggestion(u) if u.phase != DIED else None
    extras = sorted((k for k in world.pinned if k != "0"), key=int)
    newest, second = extras[-1:], extras[-2:-1]
    rush = set(alarm["pinned"]) if alarm else set()  # the loop alarm's: now, whatever their pace or views

    # A suggestion that another move has spoiled: rewritten now, whatever its comment's pace (and its views)
    mend = outdated_offers(world, extras, now, getattr(yt, "quota", None)) if (
        "save_move" in flags and hasattr(yt, "update_comment")) else set()

    def due(v, slot):
        gap = (PINNED_MIN_INTERVAL_S if v == "0" or v in newest else PINNED_EXTRA_MIN_INTERVAL_S if v in second
               else PINNED_OLD_EXTRA_MIN_INTERVAL_S)
        return force_pinned or v in rush or v in mend or slot.get("at") is None or now - slot["at"] >= gap
    # What the status comments would say, before any names: where that hasn't
    # changed since a comment was written, there is nothing to rewrite there, and
    # no names to look up (that read of every comment and the chat costs ~10 units).
    up, down, covers = board_scores(world, u.generation)
    tally = comment_counts(world, u.generation)
    basis = admission.keyed(world.key, "pinned-basis", json.dumps(
        [status_line, world.recent, world.recent_by, up, down, covers, tally, world.pinned_suggest, pinned_link]
        + ([goal] if goal else [])))

    if alarm:  # (written since with what it says now: nothing to rush)
        alarm["pinned"] = [v for v in alarm["pinned"] if v in world.pinned and world.pinned[v].get("basis") != basis]
        rush &= set(alarm["pinned"])

    # SKIP_WASTED_LOOKUPS: a status comment that can't be written this run (its write backing off after
    # failures, or the day's writes used up) is not wanted now. Without this, one such comment made every
    # run read every comment since launch for names (~9 units, critical) and the chat's history (5): on
    # 2026-12-10/11 slot 18 (failing with invalidCommentMetadata, backing off 24 h) and the writes past
    # the limit cost ~3,000 units a day for nothing.
    guard = "lookup_guard" in flags
    quota = getattr(yt, "quota", None) if guard else None

    def writable(v):
        if not guard:
            return True
        b = world.backoff.get("update_pinned" if v == "0" else f"update_pinned_{v}")
        if b and now < b["until"]:
            return False
        room = (quota.budget + (ALARM_DIP if v in rush else 0) - quota.used) if quota is not None else None
        return room is None or room >= 50  # (youtube.COST["comments.update"])

    def stale(v, slot):  # the main comment's "updated" stamp, when re-stamping is on
        return v == "0" and (slot.get("at") is None or bool(PINNED_RESTAMP_S) and now - slot["at"] >= PINNED_RESTAMP_S)

    def changed(v, slot):
        return force_pinned or v in mend or stale(v, slot) or slot.get("basis") != basis

    # Only where people have watched since the comment was last written: one read of
    # every video's view count (1 unit, at most every VIEWS_EVERY_S). Unknown counts count as watched.
    views: dict = {}
    if hasattr(yt, "update_comment") and hasattr(yt, "view_counts") and any(
            due(v, s) and changed(v, s) and writable(v) for v, s in world.pinned.items()):
        if now - world.views.get("at", 0) < VIEWS_EVERY_S:
            views = dict(world.views.get("counts") or {})  # read recently: wait for the next read
        else:
            try:
                views = yt.view_counts()
                world.views = {"at": now, "counts": views}
            except Exception as e:  # noqa: BLE001 - then every due comment is rewritten, as before
                events.append({"type": "youtube_error", "op": "view_counts", "error": repr(e)[:500]})

    def watched(v, slot):
        n = views.get(v)
        more = 1 if v == "0" else PINNED_SHORT_NEW_VIEWS
        return n is None or slot.get("at") is None or force_pinned or v in rush or v in mend or n >= slot.get("views", -1) + more

    def wanted_now(v, slot):
        return due(v, slot) and changed(v, slot) and watched(v, slot) and writable(v)
    board, recent = None, world.recent
    todo = hasattr(yt, "update_comment") and any(wanted_now(v, s) for v, s in world.pinned.items())
    if todo:
        # who made each move, and the leaderboard: names looked up now, never stored
        by = (world.recent_by + [None] * len(world.recent))[:len(world.recent)]
        wanted = {a for _, a in up + down} | {a.removeprefix("chat:") for a in by if a and a != "chat"}
        names = lookup_names(world, yt, comments, now, events, wanted) if wanted else {}
        board = render.leaderboard(up, down, names, world.gen_seconds, covers) or None
        recent = [render.with_author(line, a, names) for line, a in zip(world.recent, by)]
    paste = None
    if todo and "save_move" in flags and u.phase != DIED:  # a move tested to give it the most time
        if not savemove.fresh(world.save_move, u, now):
            world.save_move = savemove.search(u, f, now)
        paste = savemove.line(world.save_move, u, now, world.launch_time, world.gen_seconds)
    recent = [render.with_time(line, world.launch_time, world.gen_seconds) for line in recent]
    for v, slot in sorted(world.pinned.items(), key=lambda kv: int(kv[0])):
        if not (todo and wanted_now(v, slot)):
            continue
        main = v == "0"
        # slot["text"] is the text without its "updated <time>" stamp: the stamp
        # alone never triggers a rewrite (unless re-stamping is on). Only HMACs are
        # kept: the leaderboard names people, and names never go in the repo.
        text = admission.keyed(world.key, "pinned", render.pinned_text(
            status_line, recent, world.pinned_suggest, pinned_link, main=main, board=board, counts=tally,
            paste=paste, act_first="pinned_order" in flags, goal=goal))
        if text == slot.get("text") and not stale(v, slot):
            slot["basis"] = basis  # the same words after all (only a name could differ): nothing to write
            if v in rush:
                alarm["pinned"].remove(v)
            continue
        op = "update_pinned" if main else f"update_pinned_{v}"
        stamped = render.pinned_text(status_line, recent, world.pinned_suggest, pinned_link, main=main,
                                     stamp=render.clock(now, date=False), board=board, counts=tally, paste=paste,
                                     act_first="pinned_order" in flags, goal=goal)
        kw = {"headroom": -ALARM_DIP} if v in rush else {}
        if _display(world, op, now, lambda: yt.update_comment(slot["id"], stamped, **kw), events):
            slot["text"], slot["at"], slot["basis"] = text, now, basis
            slot.pop("offer", None)
            if paste:
                slot["offer"] = savemove.remember(world.offers, world.save_move, now)
            if v in mend:
                world.offers["fixes"] += 1
            if v in rush:
                alarm["pinned"].remove(v)
            if v in views:  # the views it had when written: the next rewrite waits for more
                slot["views"] = views[v]
            events.append({"type": "display", "what": "pinned_comment", "video": int(v)})

    # Last, and only with what's left of the quota: tell the players what their moves did (replies.py)
    if "reply_comments" in flags and u.phase != DIED:
        replies.post_replies(world, yt, comments, now, events, world.key)
    if "reply_chat" in flags and u.phase != DIED:
        replies.post_chat_summary(world, yt, landed_chat, comments, now, events, world.key)
        replies.answer_chat_asks(world, yt, asked_chat, comments, now, events, world.key)

    for d, n in PEOPLE_BEFORE.items():  # (a count of people by day, for the live page's chart)
        world.people_days.setdefault(str(d), n)
    world.people_days[str(game_day(u.generation, world.gen_seconds))] = len(world.scores)

    if events or u.generation != gen_start or counts["new"]:
        events.append({"type": "tick", "now": run_at, "gen_start": gen_start, "gen_end": u.generation,
                       "phase": u.phase, "state_hash": u.hash.hex(), "comments_new": counts["new"], "chat_new": counts.get("new_chat", 0),
                       "accepted": counts["accepted"], "rejected": counts["rejected"],
                       "queued": len(world.admission.queue)})
    return events
