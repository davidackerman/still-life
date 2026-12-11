"""SKIP_WASTED_LOOKUPS and QUIET_CHAT_POLL: quota no longer spent where it buys nothing."""
import datetime as dt

import admission
import engine
import life
import youtube
from admission import Comment
from universe import Universe, flatline_gens

LAUNCH = 1_800_000_000.0
KEY = b"k" * 16


def keyed(author):
    return admission.keyed(KEY, "author", author)


class NamesYT:
    """Status comments that can be rewritten, and a read of every comment since launch for names."""

    def __init__(self, comments=(), quota=None):
        self.comments, self.reads, self.updates = list(comments), [], []
        if quota is not None:
            self.quota = quota

    def fetch_comments(self, since, watch=(), now=None):
        self.reads.append(since)
        return self.comments

    def chat_history(self):
        self.reads.append("chat")
        return []

    def set_title(self, *a, **k):
        pass

    def set_thumbnail(self, path):
        pass

    def update_comment(self, cid, text, **kw):
        if cid == "broken":
            raise RuntimeError("HttpError 400 invalidCommentMetadata")
        if getattr(self, "quota", None) is not None:
            self.quota.spend(50, headroom=kw.get("headroom", 0))
        self.updates.append(cid)


def world():
    w = engine.World(Universe(life.mask(life.centered("acorn")), flatline_gens()), LAUNCH, key=KEY)
    w.scores = {keyed("u1"): [4320, 3]}  # on the leaderboard: its name needs the read of every comment
    return w


def test_a_status_comment_backing_off_no_longer_costs_a_names_lookup_every_run():
    for flags, lookups in ((frozenset(), 12), ({"lookup_guard"}, 3)):
        w = world()
        w.pinned = {"0": {"id": "Ugpin"}, "1": {"id": "broken"}}
        yt = NamesYT()
        for t in range(0, 3600, 300):
            engine.tick(w, LAUNCH + t, yt, flags=flags)
        assert w.backoff["update_pinned_1"]["failures"] == 3 and yt.updates == ["Ugpin"]  # tried at 0, 15 and 45 min
        assert yt.reads.count(LAUNCH) == lookups, flags  # with the guard: only for those tries; without: every run


def test_no_names_lookup_when_the_days_writes_are_used_up():
    for flags, reads in ((frozenset(), True), ({"lookup_guard"}, False)):
        q = youtube.Quota({}, LAUNCH)
        q.state["used"] = q.budget - 10
        w = world()
        w.pinned = {"0": {"id": "Ugpin"}}
        yt = NamesYT(quota=q)
        engine.tick(w, LAUNCH + 600, yt, flags=flags)
        assert yt.updates == [] and (LAUNCH in yt.reads) == reads
        q.state["used"] = 0  # room again: it goes out
        engine.tick(w, LAUNCH + 900, yt, flags=flags)
        assert yt.updates == ["Ugpin"]


def test_the_loop_alarm_still_gets_its_dip_with_the_guard_on():
    q = youtube.Quota({}, LAUNCH)
    w = world()
    w.pinned = {"0": {"id": "Ugpin"}}
    yt = NamesYT(quota=q)
    for t in range(0, 1855 * 120, 3 * 3600):  # up to the acorn's loop
        engine.tick(w, LAUNCH + t, yt, flags={"lookup_guard", "loop_alarm"})
    n = len(yt.updates)
    q.state["used"] = q.budget - 10  # the day's writes used up
    engine.tick(w, LAUNCH + 1855 * 120 + 60, yt, flags={"lookup_guard", "loop_alarm"})
    assert w.universe.phase == "FLATLINING" and yt.updates[n:] == ["Ugpin"]


# ------------------------------------------------------------------ the chat
def iso(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def chat_msg(mid, text, t):
    return {"id": mid, "snippet": {"type": "textMessageEvent", "publishedAt": iso(t),
                                   "textMessageDetails": {"messageText": text}},
            "authorDetails": {"channelId": "UCv", "isChatOwner": False, "displayName": "Viv"}}


class Req:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


class ChatService:
    def __init__(self):
        self.calls, self.messages = [], {}  # time -> messages to return then

    def liveChatMessages(self):
        return self

    def list(self, **kw):
        self.calls.append(self.now)
        items = self.messages.pop(self.now, [])
        return Req(lambda: {"items": items, "nextPageToken": f"p{len(self.calls)}", "pollingIntervalMillis": 2000})


def polls(quiet, minutes=60, gap=3, said=()):
    """Runs every `gap` minutes for `minutes`; a chat message at each minute in `said`. Returns poll times."""
    svc, chat = ChatService(), {"id": "LC1"}
    for m in said:
        svc.messages[m * 60] = [chat_msg(f"m{m}", "hi", LAUNCH + m * 60)]
    for m in range(0, minutes, gap):
        svc.now = m * 60
        y = youtube.YouTube(svc, "VID", youtube.Quota({}, LAUNCH), chat=chat, quiet_chat=quiet)
        y.fetch_chat(LAUNCH + m * 60)
    return [t // 60 for t in svc.calls]


def test_a_quiet_chat_is_read_every_other_run_and_a_busy_one_every_run():
    assert polls(False) == list(range(0, 60, 3))  # off: every run
    assert polls(True) == list(range(0, 60, 6))  # quiet: every ~6 minutes (twice the gap), 10 reads not 20
    busy = polls(True, said=(12,), gap=1)  # someone types at minute 12: every run (minute) for 15 minutes
    assert [m for m in busy if 12 <= m <= 27] == list(range(12, 27))
    assert [m for m in busy if m >= 27] == list(range(30, 60, 4))  # then quiet again
    assert youtube.CHAT_QUIET_AFTER_S == 15 * 60


def test_the_apis_polling_interval_is_respected():
    svc, chat = ChatService(), {"id": "LC1", "heard": LAUNCH, "polled": LAUNCH - 1, "wait_ms": 5000}
    svc.now = 0
    youtube.YouTube(svc, "VID", youtube.Quota({}, LAUNCH), chat=chat, quiet_chat=True).fetch_chat(LAUNCH)
    assert svc.calls == []  # asked to wait 5 s, and only 1 s has passed
    assert engine.flags_from_env({"SKIP_WASTED_LOOKUPS": "on"}) == {"lookup_guard"}
