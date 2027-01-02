"""Replies to moves (replies.py): under the comment, and a summary in the live chat."""
import datetime as dt
import json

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


def player(cid, author, text, t=LAUNCH + 60, video=0, owner=False, reply=False, name=""):
    return Comment(cid, author, at(t), text, video=video, by_owner=owner, reply=reply, name=name)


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


def played_before(monkeypatch):
    """Every player counts as a regular: they get the returning player's reply, not first_reply."""
    note = replies.note
    monkeypatch.setattr(replies, "note", lambda w, q, ev, eff, first, *a: note(w, q, ev, eff, False, *a))


def test_a_first_move_gets_a_plain_reply_that_explains_the_game():
    w, yt = world(), ReplyYT([player("c1", "u1", "my secret words"), player("c2", "u2", "glider 64,71 nw")])
    engine.tick(w, LAUNCH + 600, yt, flags=ON)
    assert len(yt.replies) == 2
    for _, text, _ in yt.replies:
        assert text.startswith(f"{render.REPLY_MARK} Your comment just dropped a")
        assert "a tiny world that's running live on this channel. Dots spread, move or die depending on the dots around them" in text and "Tap our name to watch it live." in text
        assert "secret" not in text and "64,71" not in text and "http" not in text and "→" not in text
        assert "It now dies " in text and text.endswith("Comment again to drop more dots.")
    assert sum("just dropped a glider (a pattern of dots) into" in t for _, t, _ in yt.replies) == 1
    yt.comments.append(player("c3", "u2", "glider 20,20 se", LAUNCH + 700))
    engine.tick(w, LAUNCH + 900, yt, flags=ON)
    last = yt.replies[-1][1]  # from then on, shorter, with where to see it; still plain words
    assert last.startswith(f"{render.REPLY_MARK} Your comment dropped a glider into the live world") and "→" not in last and "this channel" not in last
    assert f"Watch it live: {render.STREAM_URL}" in last


def test_first_reply_wording():
    u = world().universe
    u.generation = 100
    rec = {"gen": 100, "command": "random 5x5 at 30,1", "move": "random 5x5 at 30,1", "changed": True,
           "eff": {"gen": 100, "before": 2000, "after": 2000 - 27 * 30, "horizon": 30000}}
    fc = {"stuck_gen": 1190}

    def say(rec=rec, fc=fc, **eff):
        return render.first_reply({**rec, "eff": {**rec["eff"], **eff}}, u, fc, LAUNCH, 120)
    dies = render.when_at(LAUNCH, 1190 + u.flatline_gens, 120, 100)
    assert say() == ("Bot: Your comment just dropped a few dots into a tiny world that's running live on this channel. Dots spread, move or die depending on the dots around them, and "
                     f"yours set off a chain reaction that ends the world 1 day 3 hours sooner. It now dies {dies} unless another comment changes that. "
                     "Tap our name to watch it live. Comment again to drop more dots.")
    assert "and yours set off a chain reaction that keeps the world going 1 day longer. It now" in say(after=2720)
    assert "but this time yours didn't change how long the world will last. It now" in say(after=2000)
    assert "keeps the world going a lot longer." in say(after=None)
    assert "ends the world a lot sooner." in say(before=None)
    both = say(before=None, after=None, fc={"stuck_gen": None})
    assert "the dots around them. If nobody else comments, it lives at least 42 more days. Tap our name to watch it live. Comment again to change that." in both
    eraser = {**rec, "command": "block 1,1", "erase": True, "killed": 1}
    assert "just erased 1 dot in a tiny world" in say(eraser) and "and that set off a chain reaction that ends the world 1 day 3 hours sooner." in say(eraser)
    assert "just dropped a snowflake (a pattern of dots) into" in say({**rec, "command": "snowflake 9,9"})
    assert say({**rec, "changed": False}).startswith(
        "Bot: Your comment landed in a tiny world that's running live on this channel, but it didn't change anything this time. It now dies")
    assert "just dropped an acorn (a" in say({**rec, "command": "acorn 9,9"})
    u.phase, u.deadline_gen = "FLATLINING", 500
    assert "It's stuck repeating itself now, and dies " in say()
    u.phase = "CONTESTED"
    assert "it lives if it's still changing " in say(fc={"death_gen": None})
    assert "It now dies " in say(fc={"death_gen": 600})
    u.phase = "DIED"
    assert say().endswith("The world has died since.")


def test_long_span():
    assert [render.long_span(s) for s in (120, 3600, 86400, 90000, 2 * 86400 + 7200)] == [
        "2 minutes", "1 hour", "1 day", "1 day 1 hour", "2 days 2 hours"]


def test_a_comment_whose_move_landed_gets_one_reply_saying_what_it_did(monkeypatch):
    played_before(monkeypatch)
    w, yt = world(), ReplyYT([player("Ugx-raw-id", "UC-raw-author", "glider 64,71 nw")])
    engine.tick(w, LAUNCH + 600, yt, flags=ON)
    [(cid, text, headroom)] = yt.replies
    assert cid == "Ugx-raw-id" and headroom == replies.REPLY_HEADROOM
    assert text.startswith(render.REPLY_MARK + " Your comment dropped a glider into the live world")
    assert " → " not in text and "−" not in text and "64,71" not in text  # words, not figures
    assert "It now dies " in text and " unless another comment changes that." in text
    # where to see it: the live stream, and the live page opened at the generation the move landed in
    assert text.endswith(f"\nWatch it live: {render.STREAM_URL} · Replay your move, or test your next one: {render.LIVE_ADDRESS}/?gen=0")
    engine.tick(w, LAUNCH + 900, yt, flags=ON)
    engine.tick(w, LAUNCH + 1200, yt, flags=ON)
    assert len(yt.replies) == 1  # never twice
    state = str(engine.World.from_state(*w.to_state(), KEY).to_state()[0])
    assert "Ugx-raw-id" not in state and "UC-raw-author" not in state  # keyed ids only


def test_free_text_is_never_quoted_and_says_it_became_a_random_patch(monkeypatch):
    played_before(monkeypatch)
    w, yt = world(), ReplyYT([player("c1", "u1", "my secret words")])
    engine.tick(w, LAUNCH + 600, yt, flags=ON)
    [(_, text, _)] = yt.replies
    assert text.startswith(f"{render.REPLY_MARK} Your comment dropped a few dots into the live world")
    assert "secret" not in text and "words" not in text


def test_a_move_that_changed_nothing_says_so():
    rec = {"gen": 30, "command": "block 1,1", "move": "block 1,1", "changed": False}
    u = world().universe
    u.generation, fc = 100, {"stuck_gen": 1190}
    dies = render.when_at(LAUNCH, 1190 + u.flatline_gens, 120, 100)
    text = render.reply_text(rec, u, fc, LAUNCH, 120)
    assert text == (f"{render.REPLY_MARK} Your comment landed in the live world, but it didn't change anything this time. "
                    f"It now dies {dies} unless another comment changes that. Comment again to try to save it.\n"
                    f"Watch it live: {render.STREAM_URL} · Replay your move, or test your next one: {render.LIVE_ADDRESS}/?gen=30")
    eraser = {**rec, "command": "block 1,1", "move": "block 1,1 black", "erase": True, "killed": 0}
    assert "no dots there to erase" in render.reply_text(eraser, u, fc, LAUNCH, 120)


def test_a_returning_players_reply_wording():
    u = world().universe
    u.generation, fc = 100, {"stuck_gen": 1190}
    eff = {"gen": 100, "before": 2000, "after": 2000 - 25 * 30, "horizon": 30000}
    rec = {"gen": 100, "command": "glider 65,38 sw", "move": "glider 65,38 sw", "changed": True, "eff": eff}

    def say(variant=0, rec=rec, **e):
        return render.reply_text({**rec, "eff": {**eff, **e}}, u, fc, LAUNCH, 120, variant=variant).split("\n")[0]
    dies = render.when_at(LAUNCH, 1190 + u.flatline_gens, 120, 100)
    assert say() == (f"Bot: Your comment dropped a glider into the live world. That set off a chain reaction that ends the world 1 day 1 hour sooner. It now dies {dies} unless another comment changes that. "
                     "Comment again to try to save it.")
    assert len({say(v) for v in range(3)}) == 3  # they don't all end the same
    assert "a glider into the live world. That set off a chain reaction that keeps the world going 1 day longer. It now" in say(after=2720)
    assert "a glider into the live world, but that didn't change how long it will last. It now" in say(after=2000)
    assert "keeps the world going a lot longer." in say(after=None)
    assert "a glider into the live world. It now" in say(before=None, after=None)
    free = {**rec, "command": "random 5x5 at 3,4", "move": "random 5x5 at 3,4"}
    assert "Your comment dropped a few dots into the live world. That set off a chain reaction that ends the world 1 day 1 hour sooner." in say(rec=free)
    assert "Your comment dropped a few dots into the live world, but that didn't change how long" in say(rec=free, after=2000)
    assert "Your comment dropped a pink glider into the live world. That set off" in say(rec={**rec, "color": "pink"})
    eraser = {**rec, "erase": True, "killed": 3}
    assert "Your comment erased 3 dots in the live world. That set off a chain reaction that ends the world 1 day 1 hour sooner." in say(rec=eraser)
    for why, words in render.REPLY_SORRY.items():  # the bot's own suggestion: an apology only if it cost time
        assert f"1 day 1 hour sooner. {words} It now dies" in say(rec={**rec, "suggested": why})
        assert "Sorry" not in say(rec={**rec, "suggested": why}, after=2720)
        assert "Sorry" not in say(rec={**rec, "suggested": why}, after=2000)


def test_a_suggested_move_that_cost_time_is_owned_up_to(monkeypatch):
    played_before(monkeypatch)
    cost = lambda u, items, known=False: [  # noqa: E731 - every move costs 10 hours
        {"type": "effect", "gen": u.generation, "before": 3000, "after": 2700, "horizon": 30000} for _ in items]
    monkeypatch.setattr(engine, "comment_effects", cost)
    for earlier, why in ((False, "timing"), (True, "board")):
        w, yt = world(), ReplyYT()
        w.offers["shown"] = [{"move": "glider 64,71 nw", "key": [w.universe.history_base, "ALIVE"], "until": 30, "at": LAUNCH}]
        if earlier:
            yt.comments.append(player("c0", "u0", "block 5,5", LAUNCH + 130))
        yt.comments += [player("c1", "u1", "glider 64,71 nw", LAUNCH + 400), player("c2", "u2", "glider 20,20 se", LAUNCH + 700)]
        engine.tick(w, LAUNCH + 900, yt, flags=ON)
        by = {cid: text for cid, text, _ in yt.replies}
        assert render.REPLY_SORRY[why] in by["c1"] and "Sorry" not in by["c2"]


def test_owner_and_status_comments_never_get_a_reply():
    status = Comment("Ugpin", "UCowner", at(LAUNCH + 30), "Latest changes to the universe will appear here",
                     by_owner=True)
    w, yt = world(), ReplyYT([status, player("o1", "UCowner", "block 5,5", owner=True)])
    ev = engine.tick(w, LAUNCH + 600, yt, flags=ON)
    assert [e["command"] for e in ev if e["type"] == "injection"] == ["block 5,5"]  # the owner still plays
    assert yt.replies == []


def test_the_bots_own_reply_is_never_read_back_as_a_move(monkeypatch):
    played_before(monkeypatch)
    w, yt = world(), ReplyYT([player("c1", "u1", "glider 64,71 nw")])
    engine.tick(w, LAUNCH + 600, yt, flags=ON)
    [(_, text, _)] = yt.replies
    assert "a glider" in text  # it names a pattern, so it must be filtered, not parsed
    back = player("c1.bot1", "UCowner", text, LAUNCH + 610, owner=True, reply=True)
    assert engine.is_bot_reply(back)
    assert engine.is_bot_reply(player("c1.old", "UCowner", "🤖 glider 1,1 landed", owner=True, reply=True))  # as they were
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
    w2, yt2 = world(), ReplyYT([player(f"m{i}", "same", f"block {4 * i},10", LAUNCH + 60 + 120 * i)
                              for i in range(replies.REPLY_PER_AUTHOR + 3)])
    for t in range(1200, 3000, 300):
        engine.tick(w2, LAUNCH + t, yt2, flags=ON)
    assert len(yt2.replies) == replies.REPLY_PER_AUTHOR  # one person gets a few a day, not one per move


def test_the_daily_counts_start_again_each_pacific_day():
    w = world()
    r = replies.state(w, LAUNCH)
    r["comments"], r["chat"] = replies.REPLY_MAX, replies.CHAT_SUMMARY_MAX
    assert replies.state(w, LAUNCH + 3600)["comments"] == replies.REPLY_MAX
    assert replies.state(w, LAUNCH + 86400)["comments"] == 0 and w.replies["chat"] == 0


def chatter(i, text, t=LAUNCH + 60, name=None, author=None):
    return player(f"chat:m{i}", author or f"UCv{i}", text, t, video=youtube.CHAT,
                  name=f"@vw{i}" if name is None else name)


def test_the_live_chat_is_told_in_the_same_run_each_mover_by_handle():
    chat = [chatter(1, "glider 40,20"), chatter(2, "acorn 12,8 red"), chatter(3, "my secret words")]
    w, yt = world(), ReplyYT(chat=chat)
    ev = engine.tick(w, LAUNCH + 600, yt, flags=ON)
    [msg] = yt.messages
    assert msg.startswith(f"{render.REPLY_MARK} @vw1 glider 40,20 se landed: ")
    assert " · @vw2 acorn 12,8 red landed: " in msg
    assert " · @vw3 your message became a random patch at " in msg and "secret" not in msg
    assert msg.endswith(" if nobody else plays.") and len(msg) <= youtube.CHAT_MESSAGE_MAX
    assert yt.replies == []  # chat moves get the summary, not replies
    state, log = json.dumps(w.to_state()[0]), json.dumps(ev)
    assert "@vw" not in state and "@vw" not in log  # handles: in memory only, never stored or logged
    assert "chat_pending" not in state
    yt.chat = [chatter(9, "block 5,5", LAUNCH + 700)]
    engine.tick(w, LAUNCH + 800, yt, flags=ON)  # the next run: no waiting
    assert yt.messages[1].startswith(f"{render.REPLY_MARK} @vw9 block 5,5 landed: ")
    engine.tick(w, LAUNCH + 1100, yt, flags=ON)
    assert len(yt.messages) == 2  # no new moves: nothing to say


def test_one_persons_moves_go_together_and_odd_names_are_left_out():
    chat = [chatter(1, "glider 40,20", author="UCa"), chatter(2, "hello", name="Old Style Name"),
            chatter(3, "block 9,9", author="UCa", name="@vw1"), chatter(4, "rpent 30,30", name="@evil.com")]
    w, yt = world(), ReplyYT(chat=chat)
    engine.tick(w, LAUNCH + 600, yt, flags=ON)
    [msg] = yt.messages
    assert "@vw1 glider 40,20 se landed: " in msg and "; block 9,9 landed: " in msg  # one @, both moves
    assert msg.count("@vw1") == 1 and " · random patch at " in msg and "your message" not in msg.split(" · ")[1]
    assert "Old Style" not in msg and "evil" not in msg and " · rpent 30,30 landed: " in msg


@pytest.mark.parametrize("name, handle", [
    ("@AwflWaffl", "@AwflWaffl"), ("@Robloxdudeidfk", "@Robloxdudeidfk"), ("@ゆうき_01", "@ゆうき_01"),
    ("  @a-b_c.9 ", "@a-b_c.9"), ("Viv", None), ("Old Style Name", None), ("@ab", None), ("@" + "x" * 31, None),
    ("@evil.com", None), ("@john.doe", None), ("@www.site", None), ("@-dash", None), ("@a b", None),
    ("@https://x.y", None), ("@x<script>", None), ("", None), (None, None)])
def test_only_plausible_handles_are_used(name, handle):
    assert render.chat_handle(name) == handle


def test_a_long_summary_takes_two_messages_then_counts_the_rest():
    fate = "Dies Wed Dec 16, 9:40 PM ET if nobody else plays."
    eff = lambda i: {"gen": 10, "before": 2000, "after": 2000 + 37 * i, "horizon": 30000}  # noqa: E731
    recs = [{"command": f"glider {i},{i} se", "move": f"glider {i},{i} se blue", "changed": True, "eff": eff(i),
             "who": f"@player_number_{i}", "author": i} for i in range(1, 15)]
    two = render.chat_summaries(recs[:4], fate, 720, 120)
    assert len(two) == 2 and all(len(m) <= 200 for m in two)
    assert two[0].endswith(" …") and two[1].endswith(fate) and " · and " not in two[1]
    assert sum(m.count("@player_number_") for m in two) == 4  # all four told
    many = render.chat_summaries(recs, fate, 720, 120)
    assert len(many) == 2 and all(len(m) <= 200 for m in many) and " · and " in many[1]
    told = sum(m.count("@player_number_") for m in many)
    assert many[1].endswith(f" · and {14 - told} more. {fate}")
    one = render.chat_summaries(recs, fate, 720, 120, most=1)
    assert len(one) == 1 and " more. " in one[0]
    assert render.chat_summaries(recs[:1], fate, 720, 120) == [
        f"{render.REPLY_MARK} @player_number_1 glider 1,1 se blue landed: +1h 14m. {fate}"]


def test_two_movers_read_as_replies_to_each():
    eff = lambda g: {"gen": 10, "before": 2000, "after": 2000 + g, "horizon": 30000}  # noqa: E731
    recs = [{"command": "random 5x5 at 90,12", "move": "random 5x5 at 90,12", "changed": True, "eff": eff(300),
             "who": "@FirstViewer", "author": 1},
            {"command": "acorn 127,37", "move": "acorn 127,37 red", "changed": True, "eff": eff(90),
             "who": "@SecondViewer", "author": 2}]
    assert render.chat_summaries(recs, "Dies Mon 2:12 AM ET if nobody else plays.", 720, 120) == [
        f"{render.REPLY_MARK} @FirstViewer your message became a random patch at 90,12: +10h · @SecondViewer acorn "
        "127,37 red landed: +3h. Dies Mon 2:12 AM ET if nobody else plays."]


def test_a_shorter_wording_before_a_second_message():
    fate = "Dies Mon 2:12 AM ET if nobody else plays."
    eff = lambda g: {"gen": 10, "before": 2000, "after": 2000 + g, "horizon": 30000}  # noqa: E731
    recs = [{"command": "random 5x5 at 6,43", "move": "random 5x5 at 6,43", "changed": True, "eff": eff(-480),
             "who": "@example_viewer", "author": 1},
            {"command": "acorn 127,37", "move": "acorn 127,37 red", "changed": True, "eff": eff(-330),
             "who": "@another-viewer", "author": 2},
            {"command": "random 5x5 at 14,38", "move": "random 5x5 at 14,38", "changed": True, "eff": eff(300),
             "who": "@third-viewer", "author": 3}]
    [msg] = render.chat_summaries(recs, fate, 720, 120)  # the full wording is over 200: one message all the same
    assert msg == (f"{render.REPLY_MARK} @example_viewer random patch at 6,43: −16h · @another-viewer acorn 127,37 red: "
                   f"−11h · @third-viewer random patch at 14,38: +10h. {fate}")


def test_one_mention_per_person_per_15_minutes():
    w, yt = world(), ReplyYT(chat=[chatter(1, "hello", LAUNCH + 60, author="UCsame")])
    engine.tick(w, LAUNCH + 120, yt, flags=ON)
    assert yt.messages[-1].startswith(f"{render.REPLY_MARK} @vw1 your message became a random patch at ")
    yt.chat = [chatter(2, "hi again", LAUNCH + 400, author="UCsame", name="@vw1"), chatter(3, "glider 9,9")]
    t2 = LAUNCH + 120 + 5 * 60
    engine.tick(w, t2, yt, flags=ON)  # 5 minutes later: listed, but not @mentioned (and not "your")
    second = yt.messages[-1]
    assert "random patch at " in second and "@vw1" not in second and "your message" not in second
    assert "@vw3 glider 9,9 se landed: " in second  # others still are
    yt.chat = [chatter(4, "back", LAUNCH + 1000, author="UCsame", name="@vw1")]
    engine.tick(w, LAUNCH + 120 + 16 * 60, yt, flags=ON)  # 16 minutes after the mention: @ again
    assert yt.messages[-1].startswith(f"{render.REPLY_MARK} @vw1 your message became a random patch at ")
    mentioned = w.replies["mentioned"]
    assert mentioned == {admission.keyed(KEY, "author", "UCsame"): LAUNCH + 120 + 16 * 60,
                         admission.keyed(KEY, "author", "UCv3"): t2}  # keyed ids and times only
    state = json.dumps(w.to_state()[0])
    assert "@vw" not in state and "UCsame" not in state and "UCv3" not in state
    replies.state(w, LAUNCH + 120 + 16 * 60 + replies.MENTION_KEEP_S)
    assert w.replies["mentioned"] == {}  # forgotten after an hour


def test_moves_that_cant_be_told_now_are_let_go():
    w, yt = world(), ReplyYT(chat=[chatter(1, "glider 40,20")], chat_live=False)
    engine.tick(w, LAUNCH + 600, yt, flags=ON)  # nothing live (or over the quota): not posted
    yt.chat_live = True
    engine.tick(w, LAUNCH + 900, yt, flags=ON)
    assert yt.messages == [] and "chat_pending" not in w.replies  # never kept for later


def test_chat_summaries_are_capped_per_day():
    w = world()
    for i in range(replies.CHAT_SUMMARY_MAX + 3):
        t = LAUNCH + 600 + i * 300
        engine.tick(w, t, ReplyYT(chat=[chatter(i, f"block {i},5", t - 30)]), flags=ON)
    assert w.replies["chat"] == replies.CHAT_SUMMARY_MAX == 30


def test_old_state_with_chat_moves_waiting_drops_them():
    w = world()
    w.replies = {"day": replies._day(LAUNCH), "comments": 0, "chat": 1, "authors": {}, "done": {}, "pending": [],
                 "chat_pending": [{"gen": 1, "command": "block 1,1", "move": "block 1,1", "changed": True,
                                   "at": LAUNCH}], "chat_at": LAUNCH}
    replies.state(w, LAUNCH + 60)
    assert "chat_pending" not in w.replies and "chat_at" not in w.replies and w.replies["chat"] == 1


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


def test_a_place_and_a_color_read_naturally_in_replies_and_the_chat(monkeypatch):
    played_before(monkeypatch)
    w = world()
    yt = ReplyYT([player("c1", "u1", "45x35 blue")],
                 chat=[player("chat:m1", "UCv1", "12 7 pink", video=youtube.CHAT, name="@vw1")])
    engine.tick(w, LAUNCH + 600, yt, flags=ON)
    [(_, text, _)] = yt.replies
    assert text.startswith(f"{render.REPLY_MARK} Your comment dropped a few blue dots into the live world")
    [msg] = yt.messages
    assert msg.startswith(f"{render.REPLY_MARK} @vw1 your message became a pink random patch at 12,7: ")
    rec = {"command": "random 5x5 at 45,35", "move": "random 5x5 at 45,35 blue", "changed": True,
           "eff": {"gen": 10, "before": 2000, "after": 2300, "horizon": 30000}}  # (a record from before "color")
    assert render.chat_item(rec, 720, 120, addressed=False) == "blue random patch at 45,35: +10h"


# ---------------------------------------------------------------- "help": asking for a move instead of making one
TESTED = {"move": "glider 88,12 se", "gains": [2100, 2200, 2400], "capped": False, "offsets": [2, 15, 30], "tried": 1}


def fake_search(monkeypatch, move=True):
    import savemove
    calls = []

    def search(u, forecast, now, **kw):
        calls.append(now)
        return {"key": [u.history_base, u.phase], "at": now, "gen": u.generation, **TESTED,
                **({} if move else {"move": None, "gains": []})}
    monkeypatch.setattr(savemove, "search", search)
    return calls


def test_help_lands_nothing_and_is_answered_with_a_move_just_tested(monkeypatch):
    calls = fake_search(monkeypatch)
    w, yt = world(), ReplyYT([player("Ugx-help", "UC-asker", "what should I type?")])
    ev = engine.tick(w, LAUNCH + 600, yt, flags=ON)
    assert not [e for e in ev if e["type"] == "injection"] and w.admission.queue == []  # no cells
    assert [e for e in ev if e["type"] == "tick"][0]["rejected"] == {"asked": 1}
    [(cid, text, _)] = yt.replies
    assert cid == "Ugx-help" and text.startswith(render.REPLY_MARK + " If nobody else comments, it ")
    assert "Want to save it? Comment: glider 88,12 se (adds about 3 days if you send it by Fri 4:10 AM ET " \
           "and nobody else comments first). After that, test a fresh one on the live page: " in text
    assert text.endswith(render.LIVE_ADDRESS) and "what should I type" not in text and len(calls) == 1
    engine.tick(w, LAUNCH + 900, yt, flags=ON)
    assert len(yt.replies) == 1  # never twice
    state = json.dumps(w.to_state()[0])
    assert "Ugx-help" not in state and "UC-asker" not in state  # keyed ids only


def test_messages_that_only_mention_help_or_end_in_a_question_mark_still_play():
    texts = ["I'll help save it!", "help this world live", "is it dead?", "glider?"]
    w, yt = world(), ReplyYT([player(f"c{i}", f"u{i}", t, LAUNCH + 60 + i) for i, t in enumerate(texts)])
    ev = engine.tick(w, LAUNCH + 600, yt, flags=ON)
    moves = [e["command"] for e in ev if e["type"] == "injection"]
    assert len(moves) == 4 and sum(m.startswith("random 5x5 at ") for m in moves) == 3 and "asked" not in str(ev)
    assert any(m.startswith("glider ") for m in moves)  # "glider?": a glider at the comment's spot


def test_help_with_a_move_in_it_is_that_move():
    w, yt = world(), ReplyYT([player("c1", "u1", "help glider 40,20")])
    ev = engine.tick(w, LAUNCH + 600, yt, flags=ON)
    assert [e["command"] for e in ev if e["type"] == "injection"] == ["glider 40,20 se"]


@pytest.mark.parametrize("text,ask", [
    ("help", True), ("Help!", True), ("?", True), ("best move?", True), ("what's the best move?", True),
    ("What should I comment", True), ("any ideas?", True), ("how do I play?", True), ("hint 💡", True),
    ("help glider", False), ("what should I type, 40,20?", False), ("help red", False), ("helpful", False),
    ("I alone will save this planet", False), ("hello", False), ("what is this", False), ("glider", False),
    # only a message that is nothing but the question: containing "help" or ending in "?" is not enough
    ("I'll help save it!", False), ("help this world live", False), ("is it dead?", False), ("glider?", False),
    ("help 12 7", False), ("best move: acorn", False), ("?? 40,20", False)])
def test_what_counts_as_asking(text, ask):
    import commands
    assert commands.asks(text) is ask


def test_when_nothing_tried_is_sure_to_help_the_answer_says_any_move_is_a_gamble(monkeypatch):
    fake_search(monkeypatch, move=False)
    w, yt = world(), ReplyYT([player("c1", "u1", "help")])
    engine.tick(w, LAUNCH + 600, yt, flags=ON)
    [(_, text, _)] = yt.replies
    assert "any move is a gamble" in text and "Paste" not in text and text.endswith(render.LIVE_ADDRESS)


def test_help_in_the_live_chat_is_answered_in_the_chat_by_handle(monkeypatch):
    calls = fake_search(monkeypatch)
    w, yt = world(), ReplyYT(chat=[chatter(1, "help"), chatter(2, "best move?"), chatter(3, "glider 40,20")])
    ev = engine.tick(w, LAUNCH + 600, yt, flags=ON)
    assert [e["command"] for e in ev if e["type"] == "injection"] == ["glider 40,20 se"]
    summary, answer = yt.messages
    assert "@vw3 glider 40,20 se landed" in summary
    assert answer == (f"{render.REPLY_MARK} @vw1 @vw2: Paste glider 88,12 se by Fri 4:10 AM ET (adds about 3 days if "
                      "nobody else comments first)")
    assert len(answer) <= youtube.CHAT_MESSAGE_MAX and len(calls) == 1 and yt.replies == []
    state, log = json.dumps(w.to_state()[0]), json.dumps(ev)
    assert "@vw" not in state and "@vw" not in log


def test_help_is_answered_first_and_shares_the_caps(monkeypatch):
    fake_search(monkeypatch)
    w = world()
    yt = ReplyYT([player(f"m{i}", f"u{i}", f"glider {10 * i},5", LAUNCH + 60 + i) for i in range(3)]
                 + [player("h1", "uh", "help", LAUNCH + 70)])
    engine.tick(w, LAUNCH + 600, yt, flags=ON)
    assert len(yt.replies) == replies.REPLY_PER_RUN and yt.replies[0][0] == "h1"


def test_help_is_left_alone_when_replies_are_off(monkeypatch):
    calls = fake_search(monkeypatch)
    w, yt = world(), ReplyYT([player("c1", "u1", "help")], chat=[chatter(1, "help")])
    ev = engine.tick(w, LAUNCH + 600, yt)
    assert yt.replies == [] and yt.messages == [] and calls == []
    assert not [e for e in ev if e["type"] == "injection"]  # still no cells
