"""Telling players what their move did: a reply under each comment whose move landed, and one summary
message in the live chat for the chat's moves (REPLIES: off | comments | chat | on, a repository variable).

Shorts get ~1K views, but few viewers comment a move. A reply ("glider 40,20 landed Fri 3:14 PM ET:
+1d 6h ...") notifies the commenter and shows everyone else that a comment really plays.

Both are writes (50 quota units each), so they are capped and come last: at most REPLY_MAX comment
replies a day (people who never played before first, then the biggest change to its lifespan; a few kept
for newcomers), at most CHAT_SUMMARY_MAX chat summaries a day and one per run, all non-critical and
REPLY_HEADROOM under the write limit, so the reads and the status comments and titles keep their share.

Never a reply to the channel's own comments or its status comments, and never the comment's own
words: only the move as the board read it ("Your comment became a random patch at 56,3"). What was
replied to is kept as keyed ids only (admission.py's data policy), so nothing is ever replied to twice.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import admission
import render

REPLY_MAX = 12  # comment replies a (Pacific, as the quota) day
REPLY_KEEP_FOR_NEW = 4  # of those, the last few only for people who never played before
REPLY_PER_AUTHOR = 2  # replies a day to any one person (keyed)
REPLY_PER_RUN = 3
REPLY_PENDING_S = 6 * 3600  # a move not replied to by then is let go (its news is old)
REPLY_HEADROOM = 300  # replies and summaries stop this far under the write limit (youtube.Quota.spend)
CHAT_SUMMARY_MAX = 12  # live-chat summaries a day
CHAT_SUMMARY_GAP_S = 10 * 60  # between two summaries; the moves in between wait for the next one
CHAT_PENDING_S = 2 * 3600
PACIFIC = ZoneInfo("America/Los_Angeles")


def _day(now: float) -> str:
    return dt.datetime.fromtimestamp(now, PACIFIC).date().isoformat()


def state(world, now: float) -> dict:
    """world.replies, with today's counts (a new Pacific day starts them at 0) and old records let go."""
    r = world.replies
    if r.get("day") != _day(now):
        r.update(day=_day(now), comments=0, chat=0, authors={})
    for k in ("pending", "chat_pending"):
        r.setdefault(k, [])
    r.setdefault("done", {})
    r["pending"] = [p for p in r["pending"] if now - p["at"] < REPLY_PENDING_S and p["comment"] not in r["done"]]
    r["chat_pending"] = [p for p in r["chat_pending"] if now - p["at"] < CHAT_PENDING_S]
    r["done"] = {k: t for k, t in r["done"].items() if now - t < admission.RETENTION_S}
    return r


def note(world, q: dict, ev: dict, eff: dict | None, first: bool, now: float, flags) -> None:
    """Remember a move that just landed (the queued move `q`, its injection event and effect) for a reply
    later this run or on a later one. Game data and keyed ids only."""
    chat = bool(q.get("chat"))
    if ("reply_chat" if chat else "reply_comments") not in flags:
        return
    r = state(world, now)
    rec = {"gen": ev["gen"], "command": ev["command"], "move": render.move_text(ev), "changed": bool(ev["changed"]),
           "at": now, **({"erase": True, "killed": ev.get("killed", 0)} if ev.get("erase") else {}),
           **({"eff": {k: eff[k] for k in ("gen", "before", "after", "horizon")}} if eff else {})}
    if chat:
        r["chat_pending"].append(rec)
    elif q["comment"] not in r["done"]:
        r["pending"].append({**rec, "comment": q["comment"], "author": q["author"], "first": first})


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
    if not r["pending"]:
        return 0
    found = {admission.keyed(key, "comment", c.id): c for c in comments if c.video >= 0}
    mine = [p for p in r["pending"] if p["comment"] in found and found[p["comment"]].by_owner]
    for p in mine:  # the channel's own moves: no reply (and none later)
        r["done"][p["comment"]] = now
    ready = [p for p in r["pending"] if p["comment"] in found and p["comment"] not in r["done"]]
    ready.sort(key=lambda p: (not p["first"], -_gain(p), p["gen"]))
    import engine
    fate = render.fate_line(world.universe, world.forecast, world.launch_time, world.gen_seconds,
                            engine.FORECAST_GENS)
    posted = 0
    for p in ready:
        if posted >= REPLY_PER_RUN or r["comments"] >= REPLY_MAX:
            break
        if not p["first"] and r["comments"] >= REPLY_MAX - REPLY_KEEP_FOR_NEW:
            continue
        if r["authors"].get(p["author"], 0) >= REPLY_PER_AUTHOR:
            r["done"][p["comment"]] = now  # enough for this person today: let it go
            continue
        text = render.reply_text(p, fate, world.launch_time, world.gen_seconds, world.universe.flatline_gens,
                                 variant=int(p["comment"][:8], 16))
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


def post_chat_summary(world, yt, now: float, events: list[dict]) -> bool:
    """One message in the live chat about the chat's moves since the last one, at most every
    CHAT_SUMMARY_GAP_S and CHAT_SUMMARY_MAX a day. True if posted."""
    if not hasattr(yt, "insert_chat_message"):
        return False
    r = state(world, now)
    if not r["chat_pending"] or r["chat"] >= CHAT_SUMMARY_MAX or now - r.get("chat_at", 0) < CHAT_SUMMARY_GAP_S:
        return False
    import engine
    fate = render.fate_line(world.universe, world.forecast, world.launch_time, world.gen_seconds,
                            engine.FORECAST_GENS, short=True)
    text = render.chat_summary(r["chat_pending"], fate, world.universe.flatline_gens, world.gen_seconds)
    sent = {}
    out = _post(world, "chat_summary", now, lambda: sent.setdefault(
        "id", yt.insert_chat_message(text, headroom=REPLY_HEADROOM)), events)
    if out != "ok" or not sent.get("id"):  # skipped, failed, or no chat live: the moves wait (a while)
        return False
    events.append({"type": "display", "what": "chat_summary", "moves": len(r["chat_pending"])})
    r["chat"] += 1
    r["chat_at"] = now
    r["chat_pending"] = []
    return True
