"""Replies to moves (replies.py): under the comment, and a summary in the live chat."""
import datetime as dt

import pytest

import admission
import engine
import life
import render
import replies
import youtube
from admission import Comment
from universe import Universe, flatline_gens

LAUNCH = 1_800_000_000.0
KEY = b"k" * 16
ON = frozenset({"reply_comments", "reply_chat"})


def world():
    return engine.World(Universe(life.mask(life.centered("acorn")), flatline_gens()), LAUNCH, key=KEY)


def at(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def player(cid, author, text, t=LAUNCH + 60, video=0, owner=False, reply=False):
    return Comment(cid, author, at(t), text, video=video, by_owner=owner, reply=reply)


class ReplyYT:
    """Comments in; title, thumbnail, status comments, replies and chat messages out (recorded)."""

    def __init__(self, comments=(), chat=(), chat_live=True):
        self.comments, self.chat = list(comments), list(chat)
        self.chat_live = chat_live
        self.titles, self.thumbs, self.updates, self.replies, self.messages = [], 0, [], [], []
        self.skip = set()

    def fetch_comments(self, since, watch=(), now=None):
        return self.comments

    def fetch_chat(self, now=None):
        out, self.chat = self.chat, []
        return out

    def set_title(self, t, grid_text="", **kw):
        self.titles.append(t)

    def set_thumbnail(self, path):
        self.thumbs += 1

    def update_comment(self, cid, text, **kw):
        self.updates.append((cid, text))

    def reply_to_comment(self, cid, text, headroom=0):
        if "reply" in self.skip:
            raise youtube.QuotaExceeded("over budget")
        self.replies.append((cid, text, headroom))
        return f"{cid.split('.')[0]}.bot{len(self.replies)}"

    def insert_chat_message(self, text, headroom=0):
        if not self.chat_live:
            return None
        assert len(text) <= youtube.CHAT_MESSAGE_MAX
        self.messages.append(text)
        return f"msg{len(self.messages)}"


def test_a_comment_whose_move_landed_gets_one_reply_saying_what_it_did():
    w, yt = world(), ReplyYT([player("Ugx-raw-id", "UC-raw-author", "glider 64,71 nw")])
    engine.tick(w, LAUNCH + 600, yt, flags=ON)
    [(cid, text, headroom)] = yt.replies
    assert cid == "Ugx-raw-id" and headroom == replies.REPLY_HEADROOM
    assert text.startswith(render.REPLY_MARK + " ") and "glider 64,71 nw" in text and "Fri 3:00 AM ET" in text
    assert " → " in text and "left)" in text  # its effect: before → after
    assert "If nobody else comments, it now dies " in text
    # where to see it: the live stream, and the live page opened at the generation the move landed in
    assert text.endswith(f"\nWatch it live: {render.STREAM_URL} · Replay your move: {render.LIVE_ADDRESS}/?gen=0")
    engine.tick(w, LAUNCH + 900, yt, flags=ON)
    engine.tick(w, LAUNCH + 1200, yt, flags=ON)
    assert len(yt.replies) == 1  # never twice
    state = str(engine.World.from_state(*w.to_state(), KEY).to_state()[0])
    assert "Ugx-raw-id" not in state and "UC-raw-author" not in state  # keyed ids only


def test_free_text_is_never_quoted_and_says_it_became_a_random_patch():
    w, yt = world(), ReplyYT([player("c1", "u1", "my secret words")])
    engine.tick(w, LAUNCH + 600, yt, flags=ON)
    [(_, text, _)] = yt.replies
    assert text.startswith(f"{render.REPLY_MARK} Your comment became a random patch at ")
    assert "secret" not in text and "words" not in text


def test_a_move_that_changed_nothing_says_so():
    rec = {"gen": 30, "command": "block 1,1", "move": "block 1,1", "changed": False}
    text = render.reply_text(rec, "If nobody else comments, it now dies Wed 9:40 PM ET.", LAUNCH, 120, 720)
    assert text == (f"{render.REPLY_MARK} block 1,1 landed Fri 4:00 AM ET, but didn't change the board. "
                    "If nobody else comments, it now dies Wed 9:40 PM ET.\n"
                    f"Watch it live: {render.STREAM_URL} · Replay your move: {render.LIVE_ADDRESS}/?gen=30")
    eraser = {**rec, "command": "block 1,1", "move": "block 1,1 black", "erase": True, "killed": 0}
    assert "nothing alive there to erase" in render.reply_text(eraser, "", LAUNCH, 120, 720)


def test_owner_and_status_comments_never_get_a_reply():
    status = Comment("Ugpin", "UCowner", at(LAUNCH + 30), "Latest changes to the universe will appear here",
                     by_owner=True)
    w, yt = world(), ReplyYT([status, player("o1", "UCowner", "block 5,5", owner=True)])
    ev = engine.tick(w, LAUNCH + 600, yt, flags=ON)
    assert [e["command"] for e in ev if e["type"] == "injection"] == ["block 5,5"]  # the owner still plays
    assert yt.replies == []


def test_the_bots_own_reply_is_never_read_back_as_a_move():
    w, yt = world(), ReplyYT([player("c1", "u1", "glider 64,71 nw")])
    engine.tick(w, LAUNCH + 600, yt, flags=ON)
    [(_, text, _)] = yt.replies
    assert "glider 64,71" in text  # it names a move, so it must be filtered, not parsed
    back = player("c1.bot1", "UCowner", text, LAUNCH + 610, owner=True, reply=True)
    assert engine.is_bot_reply(back)
    yt.comments.append(back)
    ev = engine.tick(w, LAUNCH + 900, yt, flags=frozenset())  # even with replies turned off again
    assert not [e for e in ev if e["type"] == "injection"]
    assert admission.keyed(KEY, "comment", "c1.bot1") in w.admission.seen  # and remembered as not a move
    by_hand = player("c2.r", "UCowner", "glider 5,5 thanks!", LAUNCH + 620, owner=True, reply=True)
    assert not engine.is_bot_reply(by_hand)  # the owner's own replies still play


def test_a_reply_under_a_reply_goes_in_its_thread():
    class Comments:
        def __init__(self):
            self.calls = []

        def comments(self):
            return self

        def insert(self, part, body):
            self.calls.append(body)
            return type("R", (), {"execute": lambda s: {"id": "T1.new"}})()
    svc = Comments()
    y = youtube.YouTube(svc, "VID", youtube.Quota({}, LAUNCH))
    assert y.reply_to_comment("T1.R9", "🤖 hi") == "T1.new"
    assert svc.calls == [{"snippet": {"parentId": "T1", "textOriginal": "🤖 hi"}}] and y.quota.used == 50


def test_chat_messages_are_posted_to_the_live_chat_within_200_characters():
    class Chat:
        def __init__(self):
            self.calls = []

        def liveChatMessages(self):
            return self

        def insert(self, part, body):
            self.calls.append(body)
            return type("R", (), {"execute": lambda s: {"id": "M1"}})()
    svc = Chat()
    y = youtube.YouTube(svc, "VID", youtube.Quota({}, LAUNCH), chat={"id": "LC1"})
    assert y.insert_chat_message("3 moves landed") == "M1" and y.quota.used == 50
    assert svc.calls == [{"snippet": {"liveChatId": "LC1", "type": "textMessageEvent",
                                      "textMessageDetails": {"messageText": "3 moves landed"}}}]
    with pytest.raises(ValueError):
        y.insert_chat_message("x" * 201)
    none = youtube.YouTube(svc, "VID", youtube.Quota({}, LAUNCH), chat={})
    assert none.insert_chat_message("hi") is None and none.quota.used == 0  # nothing live: nothing spent


def test_replies_give_way_to_the_other_writes():
    q = youtube.Quota({}, LAUNCH)
    q.state["used"] = q.budget - replies.REPLY_HEADROOM - 49
    with pytest.raises(youtube.QuotaExceeded):
        q.spend(50, headroom=replies.REPLY_HEADROOM)  # a reply would eat into the titles' share
    q.spend(50)  # a status comment still fits
    w, yt = world(), ReplyYT([player("c1", "u1", "glider 64,71 nw")])
    yt.skip.add("reply")
    ev = engine.tick(w, LAUNCH + 600, yt, flags=ON)
    assert yt.replies == [] and any(e["type"] == "display_skipped" and e["op"] == "reply_comment" for e in ev)
    assert len(w.replies["pending"]) == 1  # tried again on a later run
    yt.skip.clear()
    engine.tick(w, LAUNCH + 900, yt, flags=ON)
    assert len(yt.replies) == 1 and w.replies["pending"] == []


def test_replies_are_capped_and_newcomers_come_first():
    w = world()
    w.scores = {admission.keyed(KEY, "author", f"old{i}"): [0, 1] for i in range(20)}  # people who played before
    old = [player(f"o{i}", f"old{i}", f"block {4 * i},{10}", LAUNCH + 60) for i in range(15)]
    new = [player(f"n{i}", f"new{i}", f"block {4 * i},{40}", LAUNCH + 60) for i in range(6)]
    yt = ReplyYT(old + new)
    for t in range(600, 600 + 12 * 300, 300):
        engine.tick(w, LAUNCH + t, yt, flags=ON)
    ids = [cid for cid, _, _ in yt.replies]
    assert set(ids[:6]) == {f"n{i}" for i in range(6)}  # the newcomers first
    keep = replies.REPLY_MAX - replies.REPLY_KEEP_FOR_NEW  # then returning players, but not the last few replies
    assert len(ids) == keep and sum(cid.startswith("o") for cid in ids) == keep - 6
    later = [player(f"l{i}", f"late{i}", f"block {4 * i},{60}", LAUNCH + 5000) for i in range(6)]
    yt.comments += later
    for t in range(5100, 5100 + 6 * 300, 300):
        engine.tick(w, LAUNCH + t, yt, flags=ON)
    ids = [cid for cid, _, _ in yt.replies]
    assert len(ids) == replies.REPLY_MAX == w.replies["comments"]  # the kept few went to newcomers who came later
    assert sum(cid.startswith("l") for cid in ids) == replies.REPLY_KEEP_FOR_NEW
    w2, yt2 = world(), ReplyYT([player(f"m{i}", "same", f"block {4 * i},10", LAUNCH + 60 + 120 * i) for i in range(5)])
    for t in range(1200, 3000, 300):
        engine.tick(w2, LAUNCH + t, yt2, flags=ON)
    assert len(yt2.replies) == replies.REPLY_PER_AUTHOR  # one person gets a couple a day, not one per move


def test_the_daily_counts_start_again_each_pacific_day():
    w = world()
    r = replies.state(w, LAUNCH)
    r["comments"], r["chat"] = replies.REPLY_MAX, replies.CHAT_SUMMARY_MAX
    assert replies.state(w, LAUNCH + 3600)["comments"] == replies.REPLY_MAX
    assert replies.state(w, LAUNCH + 86400)["comments"] == 0 and w.replies["chat"] == 0


def test_the_live_chat_gets_one_summary_per_run_and_not_too_often():
    chat = [player(f"chat:m{i}", f"v{i}", t, LAUNCH + 60, video=youtube.CHAT)
            for i, t in enumerate(["glider 40,20", "acorn 12,8", "hello there"])]
    w, yt = world(), ReplyYT(chat=chat)
    engine.tick(w, LAUNCH + 600, yt, flags=ON)
    [msg] = yt.messages
    assert msg.startswith(f"{render.REPLY_MARK} 3 moves landed: glider 40,20 se ") and " · acorn 12,8 " in msg
    assert " · random patch " in msg and "hello" not in msg and len(msg) <= 200
    assert msg.endswith(" if nobody else plays.") or "No loop in sight" in msg
    assert yt.replies == []  # chat moves get the summary, not replies
    yt.chat = [player("chat:m9", "v9", "block 5,5", LAUNCH + 700, video=youtube.CHAT)]
    engine.tick(w, LAUNCH + 800, yt, flags=ON)
    assert len(yt.messages) == 1  # too soon: it waits for the next one
    engine.tick(w, LAUNCH + 600 + replies.CHAT_SUMMARY_GAP_S, yt, flags=ON)
    assert len(yt.messages) == 2 and yt.messages[1].startswith(f"{render.REPLY_MARK} 1 move landed: block 5,5 ")
    engine.tick(w, LAUNCH + 600 + 3 * replies.CHAT_SUMMARY_GAP_S, yt, flags=ON)
    assert len(yt.messages) == 2  # no new moves: nothing to say


def test_a_long_summary_counts_the_rest():
    recs = [{"command": f"glider {i},{i} se", "changed": True,
             "eff": {"gen": 10, "before": 2000, "after": 2000 + 37 * i, "horizon": 30000}} for i in range(1, 15)]
    text = render.chat_summary(recs, "Dies Wed Dec 16, 9:40 PM ET if nobody else plays.", 720, 120)
    assert len(text) <= 200 and " · and " in text and text.endswith(" more. Dies Wed Dec 16, 9:40 PM ET if nobody else plays.")


def test_chat_summaries_are_capped_per_day():
    w = world()
    for i in range(replies.CHAT_SUMMARY_MAX + 3):
        t = LAUNCH + 600 + i * replies.CHAT_SUMMARY_GAP_S
        yt = ReplyYT(chat=[player(f"chat:m{i}", "v", f"block {i},5", t - 30, video=youtube.CHAT)])
        engine.tick(w, t, yt, flags=ON)
    assert w.replies["chat"] == replies.CHAT_SUMMARY_MAX


def test_off_by_default():
    assert engine.flags_from_env({}) == frozenset()
    assert engine.flags_from_env({"REPLIES": "comments"}) == {"reply_comments"}
    assert engine.flags_from_env({"REPLIES": "on"}) >= {"reply_comments", "reply_chat"}
    chat = [player("chat:m1", "v1", "block 5,5", LAUNCH + 60, video=youtube.CHAT)]
    w, yt = world(), ReplyYT([player("c1", "u1", "glider 64,71 nw")], chat=chat)
    engine.tick(w, LAUNCH + 600, yt)
    assert yt.replies == [] and yt.messages == [] and w.replies == {}
    assert "replies" not in w.to_state()[0]  # the state file only changes once it's on


def test_old_state_without_replies_still_loads():
    w = world()
    d, hist = w.to_state()
    d.pop("replies", None)
    assert engine.World.from_state(d, hist, KEY).replies == {}


def test_effect_words():
    eff = {"gen": 100, "before": 1000, "after": 1000 + 15 * 30, "horizon": 30000}  # +15 h
    assert render.effect_words(eff, True, 720, 120) == "+15h"
    assert render.effect_words({**eff, "after": 1000 - 90}, True, 720, 120) == "−3h"
    assert render.effect_words({**eff, "after": 1000 + 720 * 2}, True, 720, 120, long=True) == "+2d (2d 6h → 4d 6h left)"
    assert render.effect_words({**eff, "after": None}, True, 720, 120) == "2d 6h → 42d+ left"
    assert render.effect_words({**eff, "after": 1000}, True, 720, 120) == "no change to its time"
    assert render.effect_words(None, False, 720, 120) == "didn't change the board"
