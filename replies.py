"""Telling players what their move did: a reply under each comment whose move landed, and one summary
message in the live chat for the chat's moves (REPLIES: off | comments | chat | on, a repository variable).

Shorts get ~1K views, but few viewers comment a move. A reply ("Your glider gave the world 1 day 6 hours
more ...") notifies the commenter and shows everyone else that a comment really plays.

Both are writes (50 quota units each), so they are capped and come last: at most REPLY_MAX comment
replies a day (people who never played before first, then the biggest change to its lifespan; a few kept
for newcomers), at most CHAT_SUMMARY_MAX chat messages a day (one per run, two when one is too long), all
non-critical and REPLY_HEADROOM under the write limit, so the reads and the status comments and titles
keep their share.

The chat summary addresses each mover by @handle, posted in the same run their messages were read, while
the handles are in memory: they are never stored (state/ is public) and never logged.

Never a reply to the channel's own comments or its status comments, and never the comment's own
words: only what the board made of it ("Your comment added a few cells, and they ..."). What was
replied to is kept as keyed ids only (admission.py's data policy), so nothing is ever replied to twice.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import admission
import render

REPLY_MAX = 12  # comment replies a (Pacific, as the quota) day
REPLY_KEEP_FOR_NEW = 4  # of those, the last few only for people who never played before
REPLY_PER_AUTHOR = 5  # replies a day to any one person (keyed)
REPLY_PER_RUN = 3
REPLY_PENDING_S = 6 * 3600  # a move not replied to by then is let go (its news is old)
ASK_PENDING_S = 2 * 3600  # a "help" not answered by then is let go
REPLY_HEADROOM = 300  # replies and summaries stop this far under the write limit (youtube.Quota.spend)
CHAT_SUMMARY_MAX = 30  # live-chat messages a day (12, ten minutes apart and kept between runs, until 2026-12-12)
CHAT_SUMMARY_PER_RUN = 2  # a run's summary may take two messages when one is too long; past that "and N more"
MENTION_GAP_S = 15 * 60  # one @mention per person per 15 minutes; in between, their moves are listed without it
MENTION_KEEP_S = 3600  # (when each was last mentioned, by keyed id: kept an hour)
PACIFIC = ZoneInfo("America/Los_Angeles")


def _day(now: float) -> str:
    return dt.datetime.fromtimestamp(now, PACIFIC).date().isoformat()


def state(world, now: float) -> dict:
    """world.replies, with today's counts (a new Pacific day starts them at 0) and old records let go."""
    r = world.replies
    if r.get("day") != _day(now):
        r.update(day=_day(now), comments=0, chat=0, authors={})
    r.setdefault("pending", [])
    r.setdefault("done", {})
    r.pop("chat_pending", None)  # (chat moves are no longer kept between runs: see post_chat_summary)
    r.pop("chat_at", None)
    r["mentioned"] = {a: t for a, t in (r.get("mentioned") or {}).items() if now - t < MENTION_KEEP_S}
    r["pending"] = [p for p in r["pending"] if now - p["at"] < REPLY_PENDING_S and p["comment"] not in r["done"]]
    r["asks"] = [a for a in r.get("asks") or [] if now - a["at"] < ASK_PENDING_S and a["comment"] not in r["done"]]
    r["done"] = {k: t for k, t in r["done"].items() if now - t < admission.RETENTION_S}
    return r


def note(world, q: dict, ev: dict, eff: dict | None, first: bool, now: float, flags, chat_out: list | None = None,
         base: int | None = None) -> None:
    """Remember a move that just landed (the queued move `q`, its injection event and effect): a comment's
    for a reply later this run or on a later one (game data and keyed ids only, in world.replies); a chat
    move's for this run's chat summary only (`chat_out`, in memory). `base`: the board's history_base just before
    it landed, to tell if it was a move the bot suggested, and whether the board had changed since."""
    chat = bool(q.get("chat"))
    if ("reply_chat" if chat else "reply_comments") not in flags:
        return
    import savemove
    r = state(world, now)
    tip = savemove.suggested(world.offers, ev["command"], base, now) if not ev.get("erase") else None
    rec = {"gen": ev["gen"], "command": ev["command"], "move": render.move_text(ev), "changed": bool(ev["changed"]),
           **({"suggested": tip} if tip else {}),
           **({"color": ev["color"]} if ev.get("color") else {}),
           "at": now, **({"erase": True, "killed": ev.get("killed", 0)} if ev.get("erase") else {}),
           **({"eff": {k: eff[k] for k in ("gen", "before", "after", "horizon")}} if eff else {})}
    if chat:
        if chat_out is not None:
            chat_out.append({**rec, "comment": q["comment"], "author": q["author"]})
    elif q["comment"] not in r["done"]:
        r["pending"].append({**rec, "comment": q["comment"], "author": q["author"], "first": first})


def note_asks(world, asked: list[dict], now: float, flags) -> list[dict]:
    """Keep this run's comments that asked for a move ("help": admission's counts["asks"], keyed ids only) for an
    answer this run or a later one. The live chat's are returned instead, to answer this run (handles: in memory)."""
    if not asked:
        return []
    r = state(world, now)
    chat = []
    for a in asked:
        if a["chat"]:
            if "reply_chat" in flags:
                chat.append(a)
        elif "reply_comments" in flags and a["comment"] not in r["done"]:
            r["asks"].append({"comment": a["comment"], "author": a["author"], "at": now})
    return chat


def _tested(world, now: float) -> dict | None:
    """The move to suggest: the status comments' search if it's for this board and recent (savemove.fresh), else a
    new one (one a run at most: it's then fresh for the rest of the run)."""
    import savemove
    u = world.universe
    if u.phase == "DIED":
        return None
    if not savemove.fresh(world.save_move, u, now):
        world.save_move = savemove.search(u, world.forecast, now)
    return world.save_move


def _gain(rec: dict) -> int:
    return abs(render.effect_gain(rec["eff"])) if rec.get("eff") else 0


def _post(world, op: str, now: float, call, events: list[dict]) -> str:
    """Run one write: "ok", "skip" (quota: try again later), "fail" (logged, backed off) or "wait" (backing off)."""
    import engine
    b = world.backoff.get(op)
    if b and now < b["until"]:
        return "wait"
    try:
        call()
    except Exception as e:  # noqa: BLE001 - a reply never stops the run
        if getattr(e, "skip", False):
            events.append({"type": "display_skipped", "op": op, "reason": str(e)})
            return "skip"
        failures = (b["failures"] if b else 0) + 1
        until = now + min(engine.BACKOFF_MAX_S, engine.BACKOFF_BASE_S * 2 ** (failures - 1))
        world.backoff[op] = {"until": until, "failures": failures}
        events.append({"type": "youtube_error", "op": op, "error": repr(e)[:500], "retry_after": until})
        return "fail"
    world.backoff.pop(op, None)
    return "ok"


def post_replies(world, yt, comments: list, now: float, events: list[dict], key: bytes) -> int:
    """Reply under this run's comments whose moves landed (this run or recently), within the caps.
    `comments`: the comments read this run (with their real ids, in memory only). Returns replies posted."""
    if not hasattr(yt, "reply_to_comment"):
        return 0
    r = state(world, now)
    if not r["pending"] and not r["asks"]:
        return 0
    found = {admission.keyed(key, "comment", c.id): c for c in comments if c.video >= 0}
    posted = _answer_asks(world, yt, r, found, now, events, key)
    mine = [p for p in r["pending"] if p["comment"] in found and found[p["comment"]].by_owner]
    for p in mine:  # the channel's own moves: no reply (and none later)
        r["done"][p["comment"]] = now
    ready = [p for p in r["pending"] if p["comment"] in found and p["comment"] not in r["done"]]
    ready.sort(key=lambda p: (not p["first"], -_gain(p), p["gen"]))
    import engine
    for p in ready:
        if posted >= REPLY_PER_RUN or r["comments"] >= REPLY_MAX:
            break
        if not p["first"] and r["comments"] >= REPLY_MAX - REPLY_KEEP_FOR_NEW:
            continue
        if r["authors"].get(p["author"], 0) >= REPLY_PER_AUTHOR:
            r["done"][p["comment"]] = now  # enough for this person today: let it go
            continue
        if p["first"] and not r["authors"].get(p["author"]):  # new here: what this is, in plain words
            text = render.first_reply(p, world.universe, world.forecast, world.launch_time, world.gen_seconds,
                                      engine.FORECAST_GENS)
        else:
            text = render.reply_text(p, world.universe, world.forecast, world.launch_time, world.gen_seconds,
                                     engine.FORECAST_GENS, variant=int(p["comment"][:8], 16))
        new = {}
        out = _post(world, "reply_comment", now, lambda: new.setdefault(
            "id", yt.reply_to_comment(found[p["comment"]].id, text, headroom=REPLY_HEADROOM)), events)
        if out in ("skip", "wait"):
            break
        r["done"][p["comment"]] = now  # replied, or it failed (e.g. deleted): never twice
        if out == "ok":
            posted += 1
            r["comments"] += 1
            r["authors"][p["author"]] = r["authors"].get(p["author"], 0) + 1
            if new.get("id"):  # our own reply: never read back as a move (also is_bot_reply)
                world.admission.seen[admission.keyed(key, "comment", new["id"])] = now
            events.append({"type": "display", "what": "reply", "gen": p["gen"], "command": p["command"],
                           "first": p["first"]})
    r["pending"] = [p for p in r["pending"] if p["comment"] not in r["done"]]
    return posted


def _answer_asks(world, yt, r: dict, found: dict, now: float, events: list[dict], key: bytes) -> int:
    """Answer the comments that asked for a move (note_asks) before any other reply, within the same caps: the
    move just tested (render.ask_reply). Returns replies posted."""
    asks = [a for a in r["asks"] if a["comment"] in found and a["comment"] not in r["done"]]
    for a in [a for a in asks if found[a["comment"]].by_owner]:
        r["done"][a["comment"]] = now  # the channel's own "help": no answer
    asks = [a for a in asks if a["comment"] not in r["done"]]
    if not asks:
        return 0
    import engine
    import savemove
    sm = _tested(world, now)
    paste = savemove.line(sm, world.universe, now, world.launch_time, world.gen_seconds)
    fate = render.fate_line(world.universe, world.forecast, world.launch_time, world.gen_seconds, engine.FORECAST_GENS)
    text = render.ask_reply(fate, paste)
    posted = 0
    for a in asks:
        if posted >= REPLY_PER_RUN or r["comments"] >= REPLY_MAX:
            break
        if r["authors"].get(a["author"], 0) >= REPLY_PER_AUTHOR:
            r["done"][a["comment"]] = now  # enough for this person today
            continue
        new = {}
        out = _post(world, "reply_comment", now, lambda: new.setdefault(
            "id", yt.reply_to_comment(found[a["comment"]].id, text, headroom=REPLY_HEADROOM)), events)
        if out in ("skip", "wait"):
            break
        r["done"][a["comment"]] = now  # answered, or it failed (e.g. deleted): never twice
        if out == "ok":
            posted += 1
            r["comments"] += 1
            r["authors"][a["author"]] = r["authors"].get(a["author"], 0) + 1
            if new.get("id"):
                world.admission.seen[admission.keyed(key, "comment", new["id"])] = now
            if paste:
                savemove.remember(world.offers, sm, now)
            events.append({"type": "display", "what": "ask_reply", "suggested": bool(paste)})
    r["asks"] = [a for a in r["asks"] if a["comment"] not in r["done"]]
    return posted


def answer_chat_asks(world, yt, asked: list[dict], comments: list, now: float, events: list[dict], key: bytes) -> int:
    """Answer this run's live-chat messages that asked for a move (note_asks): one message, the askers by @handle
    (in memory only), within the chat's daily cap. Not kept: an answer that can't be posted now is let go."""
    if not asked or not hasattr(yt, "insert_chat_message"):
        return 0
    r = state(world, now)
    if r["chat"] >= CHAT_SUMMARY_MAX:
        return 0
    import savemove
    import youtube
    names = {admission.keyed(key, "comment", c.id): c.name for c in comments if c.video < 0}
    who = []
    for a in asked:
        h = render.chat_handle(names.get(a["comment"]))
        if h and h not in who:
            who.append(h)
    sm = _tested(world, now)
    tip = savemove.short_line(sm, world.universe, now, world.gen_seconds)
    tip = tip[0].upper() + tip[1:] if tip else "Nothing I tried just now is sure to help: any move is a gamble"
    text = f"{render.REPLY_MARK} {' '.join(who) + ': ' if who else ''}{tip}"
    while len(text) > youtube.CHAT_MESSAGE_MAX and who:  # fewer names before a cut claim
        who.pop()
        text = f"{render.REPLY_MARK} {' '.join(who) + ': ' if who else ''}{tip}"
    if len(text) > youtube.CHAT_MESSAGE_MAX:
        return 0
    sent = {}
    out = _post(world, "chat_summary", now, lambda: sent.setdefault(
        "id", yt.insert_chat_message(text, headroom=REPLY_HEADROOM)), events)
    if out != "ok" or not sent.get("id"):
        return 0
    r["chat"] += 1
    if sm and sm.get("move"):
        savemove.remember(world.offers, sm, now)
    events.append({"type": "display", "what": "chat_ask", "asks": len(asked), "suggested": bool(sm and sm.get("move"))})
    return 1


def post_chat_summary(world, yt, landed: list[dict], comments: list, now: float, events: list[dict],
                      key: bytes) -> int:
    """Tell the live chat what this run's chat moves did, in the same run they were read: each mover
    addressed by @handle (render.chat_handle, from the messages read this run), one message, or two when
    one is too long (CHAT_SUMMARY_MAX a day). The handles are only in memory: nothing about these moves
    is kept, so moves whose message can't be posted now (quota, nothing live) are let go. A move read on
    an earlier run (scheduled for later) is told without a name. Returns the messages posted."""
    if not landed or not hasattr(yt, "insert_chat_message"):
        return 0
    r = state(world, now)
    room = CHAT_SUMMARY_MAX - r["chat"]
    if room <= 0:
        return 0
    names = {admission.keyed(key, "comment", c.id): c.name for c in comments if c.video < 0}
    fresh = lambda a: now - r["mentioned"].get(a, -1e18) >= MENTION_GAP_S  # noqa: E731 - not @mentioned lately
    recs = [{**m, "who": render.chat_handle(names.get(m["comment"])) if fresh(m["author"]) else None} for m in landed]
    import engine
    fate = render.fate_line(world.universe, world.forecast, world.launch_time, world.gen_seconds,
                            engine.FORECAST_GENS, short=True)
    import youtube
    texts = render.chat_summaries(recs, fate, world.universe.flatline_gens, world.gen_seconds,
                                  limit=youtube.CHAT_MESSAGE_MAX, most=min(CHAT_SUMMARY_PER_RUN, room))
    posted = 0
    for text in texts:
        sent = {}
        out = _post(world, "chat_summary", now, lambda: sent.setdefault(
            "id", yt.insert_chat_message(text, headroom=REPLY_HEADROOM)), events)
        if out != "ok" or not sent.get("id"):  # skipped, failed, or nothing live: let them go
            break
        posted += 1
        r["chat"] += 1
        for m in recs:  # who was @mentioned: their keyed id and when, never the handle
            if m["who"] and m["who"] in text:
                r["mentioned"][m["author"]] = now
    if posted:  # (counts only: no handles, no text in the log)
        events.append({"type": "display", "what": "chat_summary", "moves": len(landed), "messages": posted})
    return posted
