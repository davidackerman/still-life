"""The live stream's sound: the Shorts' sound design (explainer.soundtrack),
made while the stream runs, one video frame's worth at a time.

- when a generation turns (every 2 minutes): born cells play soft high notes and
  dying cells soft low ones, a few real cells each (pitch: height on the board,
  pan: left-right); more cells, more notes and a little louder
- a chime where a comment lands, a warm chord when a comment saves it
- music that never stops (the owner: continuous and soothing, wintery, not Christmas):
  a soft felt-piano broken chord on every eighth note, following the bed's chords, and
  a gentle celesta melody over it, made up a bar at a time from a random seed that is
  the board itself: every change on the board (a generation, a comment) gives the next
  bar a new variation, the music carrying on. Fresh comments make the next bars a
  little busier and brighter. A slower, minor version while it's stuck; quicker when a
  comment broke the loop; dying is one long fading tone
- a very quiet fireplace under it all while it lives (the cozy sweater sound)
- underneath, a low bed of slow chords. While it's alive it drifts through a
  calm progression (a chord every CHORD_S, each fading into the next); stuck or
  contested, it moves within seconds to one darker chord and holds it
The notes go through the same soft reverb as the Shorts'. Notes are rendered
once (with their reverb tails) and mixed in ahead of time.

That is the cozy sweater palette (Soundtrack: the knitted, 3D and flat looks). The
zen garden look (STREAM_LOOK=zen) has the zen sand Shorts' palette (ZenSoundtrack):
the same music made from the board, the same moods, on a soft handpan over the bed
(with slow singing-bowl swells, while SWELLS); no fire, a wind-chime cluster now and
then; soft stone toks for births, silent deaths; its stones' toks and a temple bell
where a comment lands; a warm bowl chord on a save; a low bowl fading out when it
dies. Struck tones only, no noise. make(look) picks.
"""

from __future__ import annotations

import numpy as np

import explainer as ex
from universe import ALIVE, CONTESTED, DIED, FLATLINING

SR = ex.SR  # 48 kHz, as the Shorts
LOW = [f / 2 for f in ex.NOTES[:6]]  # A2..A3, for deaths
FIRE_LEVEL, FIRE_S = 0.0024, 23.0  # the fireplace: a soft loop, made once
STEP = {ALIVE: 0.375, CONTESTED: 0.33, FLATLINING: 0.5}  # an eighth note (80 bpm alive; slower when stuck)
MAJOR, MINOR = (0, 2, 4, 7, 9), (0, 3, 5, 7, 10)  # pentatonics on A
MELODY, ARP = 0.017, 0.0085  # a melody note's level; the broken chord's, under it
RHYTHMS = [  # a bar of eighths: 1 = a melody note; the later ones busier (fresh comments pick them more)
    (1, 0, 0, 0, 1, 0, 0, 0), (1, 0, 0, 0, 1, 0, 1, 0), (1, 0, 1, 0, 1, 0, 0, 0),
    (1, 0, 1, 0, 1, 0, 1, 0), (1, 0, 1, 1, 1, 0, 1, 0), (1, 1, 1, 0, 1, 0, 1, 1)]
ARP_ORDER = (0, 1, 2, 3, 2, 1, 2, 3)  # the broken chord: root, then the chord's notes up and down
# The bed: (root, the notes above it), in A like everything else.
PROGRESSION = [  # alive, bright and wintery: A add9, E add9, F#m7, D maj9, and round again
    (110.00, (164.81, 220.00, 246.94, 277.18)),
    (82.41, (164.81, 207.65, 246.94, 369.99)),
    (92.50, (164.81, 220.00, 277.18, 329.63)),
    (73.42, (185.00, 220.00, 277.18, 329.63)),
]
HOLD = {FLATLINING: (110.00, (164.81, 220.00, 261.63)),  # A minor: stuck in a loop
        CONTESTED: (110.00, (164.81, 220.00, 246.94))}  # A sus2: a comment broke the loop; undecided
CHORD_S = 80.0  # each chord of the progression
EASE_SLOW, EASE_FAST, FAST_S = 0.012, 0.09, 6.0  # per 0.1 s: chords blend over ~25 s; a new phase in ~2 s
BED = {"root": 0.0060, "note": 0.0039}  # per voice (the root a little more: low notes sound quieter)
CHIME = (880.0, 1108.73, 1318.51)
SAVED = (220.0, 277.18, 329.63, 440.0, 554.37)
# The master: a soft limiter, tanh(DRIVE x). Below about -6 dBFS it is a plain
# gain of DRIVE; louder peaks are rounded off instead of clipped. 5.7 is the
# owner's "louder overall": 10 dB over the old 1.5 tanh(1.2 x).
DRIVE = 5.7
MAX_STEP = 6  # more generations than this at once (a restart, a pause) play no notes
AHEAD_S = 14.0  # how far ahead notes can be mixed in


class Soundtrack:
    """The cozy sweater palette (the knitted, 3D and flat looks): felt piano, celesta, a fireplace, a chime."""
    AMBIENT_LEVEL = FIRE_LEVEL
    BED_GAIN = 1.0  # the chord bed's level (ZenSoundtrack raises it when the handpan plays alone)

    def __init__(self, seed: int = 3):
        self.rng = np.random.default_rng(seed)
        self.buf = np.zeros((2, int(AHEAD_S * SR)), np.float32)  # what is still to be played
        self.t = 0  # samples made so far
        self.phase: str | None = None
        self.bed: dict = {}  # (kind, freq) -> gain now
        self.fast_until = 0  # sample: until then the bed follows the phase quickly
        self.last_chime = -SR
        self._notes: dict = {}
        self.fire = self._fire()
        self.board: np.ndarray | None = None
        self.seed = 0  # the melody's random seed: the board itself (set_board)
        self.step_next, self.step_k = int(0.5 * SR), 0
        self.bar: tuple = ()  # this bar's melody: (pitch index or None) per eighth
        self.pitch = 7  # where the melody is in the scale
        self.activity = 0.0  # 0..1: how busy the board has been lately (births, deaths, comments)

    def set_board(self, grid: np.ndarray | None) -> None:
        """The board now (the live one, or the past while it replays): it seeds the melody's next bar."""
        if grid is not None and grid is not self.board:
            import zlib
            self.seed = zlib.crc32(np.ascontiguousarray(grid).tobytes())
        self.board = grid

    def _celesta(self, f: float):
        return self._note(("cel", round(f, 2)), f, 1.8, 0.45, attack=0.004,
                          harmonics=((1, 1.0), (2, 0.06), (4, 0.16), (6, 0.03)))

    def _scale(self) -> list[float]:
        steps = MINOR if self.phase == FLATLINING else MAJOR
        return [440.0 * 2 ** ((st + 12 * o) / 12) for o in (-1, 0, 1) for st in steps]  # 15 notes, A3 up

    def _piano(self, f: float):
        return self._note(("pno", round(f, 2)), f, 2.4, 0.9, attack=0.02, harmonics=((1, 1.0), (2, 0.12), (3, 0.03)))

    def _new_bar(self) -> None:
        """This bar's melody, made up from the board's seed (and the bar number, so a still board still moves)."""
        r = np.random.default_rng((self.seed, self.step_k // 8))
        busy = min(len(RHYTHMS) - 1, int(self.activity * 4 + r.random() * 2.2))
        rhythm = RHYTHMS[busy]
        sc = self._scale()
        root, notes = self.chord()
        chord_idx = [k for k, f in enumerate(sc) if any(abs(np.log2(f / g) * 12) % 12 < 0.3 or
                                                        abs(np.log2(f / g) * 12) % 12 > 11.7 for g in (root, *notes))]
        bar, p = [], self.pitch
        for j, on in enumerate(rhythm):
            if not on:
                bar.append(None)
                continue
            p += int(r.choice((-2, -1, -1, 0, 1, 1, 2)))
            p = int(np.clip(p, 5, 13))
            if j == 0 and chord_idx:  # the downbeat lands on a note of the chord
                p = min((k for k in chord_idx if 5 <= k <= 13), key=lambda k: abs(k - p), default=p)
            bar.append(p)
        self.pitch = p if abs(p - 9) < 4 else int(p + np.sign(9 - p))  # drift back toward the middle
        self.bar = tuple(bar)

    def _step(self, at_s: float) -> None:
        """One eighth note: the broken chord, and the melody if this bar has a note here."""
        j = self.step_k % 8
        if j == 0:
            self._new_bar()
            self.activity *= 0.9
        root, notes = self.chord(self.t - int(10 * SR))  # (a little behind the bed, which eases into each chord)
        voices = (root * 2, *[f * 2 for f in notes[:3]])  # an octave up: a piano's middle
        f = voices[ARP_ORDER[j] % len(voices)]
        self._mix(self._piano(f), ARP * (1.25 if j == 0 else 1.0), at_s, pan=(-0.25, 0.25)[j % 2])
        k = self.bar[j] if j < len(self.bar) else None
        if k is not None:
            sc = self._scale()
            loud = MELODY * (0.85 + 0.3 * self.activity) * (1.15 if j == 0 else 1.0)
            self._mix(self._celesta(sc[k]), loud, at_s, pan=0.1)

    def _fire(self) -> np.ndarray:
        """A fireplace, softly: low rumble and a few muffled pops, a seamless FIRE_S loop (stereo, unit level)."""
        r = np.random.default_rng(5)
        n = int(FIRE_S * SR)
        out = np.zeros((2, n), np.float32)
        for ch in (0, 1):
            x = r.standard_normal(n).astype(np.float32)
            spec = np.fft.rfft(x)
            f = np.fft.rfftfreq(n, 1 / SR)
            spec *= 1.0 / (1.0 + (f / 180.0) ** 2) / np.sqrt(1.0 + f / 40.0)  # a low, soft rumble
            rumble = np.fft.irfft(spec, n).astype(np.float32)
            rumble /= np.abs(rumble).max() + 1e-9
            slow = 0.6 + 0.4 * np.sin(2 * np.pi * (np.arange(n) / n) * 3 + ch)  # it breathes (3 times a loop)
            out[ch] = 0.5 * rumble * slow
        for _ in range(int(FIRE_S * 1.3)):  # muffled pops, a little over one a second
            at, ch = int(r.uniform(0, n - SR // 10)), int(r.integers(0, 2))
            m = int(r.uniform(0.004, 0.012) * SR)
            pop = r.standard_normal(m) * np.exp(-np.arange(m) / (m / 4)) * r.uniform(0.2, 0.6)
            pop = np.convolve(pop, np.ones(24) / 24, "same")  # muffled: no sharp click
            out[ch, at:at + m] += pop.astype(np.float32)
            out[1 - ch, at:at + m] += 0.5 * pop.astype(np.float32)
        return out / (np.abs(out).max() + 1e-9)

    # -------------------------------------------------------------- notes
    def _note(self, key, freq, dur, decay, attack=0.014, harmonics=((1, 1.0), (2, 0.16), (3, 0.05))):
        """(dry, wet) at unit level, the wet with its whole reverb tail. Cached."""
        if key not in self._notes:
            dry = ex._note(freq, dur, 1.0, decay, attack=attack, harmonics=harmonics)
            pad = np.concatenate([dry, np.zeros(int(2.5 * SR), np.float32)])
            wet = ex._reverb(np.stack([pad, pad]))
            self._notes[key] = (pad, wet)
        return self._notes[key]

    def warm(self) -> None:
        """Render every note once up front, so the first generation doesn't stutter."""
        for o in (-1, 0, 1):  # the major tune (the minor one, while stuck, renders as it's first needed)
            for st in MAJOR:
                self._celesta(440.0 * 2 ** ((st + 12 * o) / 12))
        for root, notes in PROGRESSION:  # the broken chords
            for f in (root, *notes[:3]):
                self._piano(f * 2)
        for f in ex.NOTES:
            self._note(("born", f), f, 2.0, 0.55)
        for f in LOW:
            self._note(("died", f), f, 1.0, 0.25)
        for f in CHIME:
            self._note(("chime", f), f, 2.5, 0.8)
        for f in SAVED:
            self._note(("saved", f), f, 4.0, 1.6, attack=0.15, harmonics=((1, 1.0), (2, 0.15)))

    def _mix(self, note, amp: float, delay_s: float, pan: float = 0.0, reverb: bool = True) -> None:
        dry, wet = note
        at = int(delay_s * SR)
        n = min(len(dry), self.buf.shape[1] - at)
        if n <= 0:
            return
        a = (pan + 1) * np.pi / 4
        gains = (np.cos(a), np.sin(a))
        for ch in (0, 1):
            sig = 0.75 * dry[:n] + (0.55 * wet[ch, :n] if reverb else 0)
            self.buf[ch, at:at + n] += (amp * gains[ch] * sig).astype(np.float32)

    # -------------------------------------------------------------- events
    def generation(self, before: np.ndarray, after: np.ndarray, steps: int = 1, gain: float = 1.0) -> None:
        """A generation turned (or a comment's cells appeared): its births and deaths play.
        `gain`: softer for the rewind and the replay, which play many at once."""
        if before is None or before.shape != after.shape or steps > MAX_STEP or self.phase == DIED:
            return
        h, w = after.shape
        born = np.argwhere((after == 1) & (before == 0))
        died = np.argwhere((after == 0) & (before == 1))
        self.activity = min(1.0, self.activity * 0.7 + (len(born) + len(died)) / (300.0 * max(1.0, 1 / max(gain, 1e-3))))
        self._voices(born, "born", ex.NOTES, 4, 0.02 * gain, 0.045 * gain, 0.05, h, w)  # (softer: inside the music now)
        self._voices(died, "died", LOW, 3, 0.017 * gain, 0.035 * gain, 0.19, h, w)  # a beat after the births

    def _voices(self, cells, kind, notes, max_k, lo, hi, delay, h, w) -> None:
        count = len(cells)
        if not count:
            return
        k = int(np.clip(np.ceil(np.log2(count + 1) / 1.6), 1, max_k))  # 1 cell: 1 note ... ~250: 5
        loud = lo + (hi - lo) * min(1.0, np.log2(count + 1) / 8)
        picks = cells[self.rng.choice(count, size=k, replace=False)]
        for j, (y, x) in enumerate(sorted(picks.tolist(), key=lambda p: -p[0])):  # lowest on the board first
            f = notes[min(len(notes) - 1, int((h - 1 - y) / h * len(notes)))]
            self._mix(self._cell_note(kind, f), loud / np.sqrt(k), delay + j * 0.055, pan=x / max(1, w - 1) * 1.4 - 0.7)

    def _cell_note(self, kind: str, f: float):
        """A born ("born") or dying ("died") cell's note at pitch f."""
        return self._note((kind, f), f, *((2.0, 0.55) if kind == "born" else (1.0, 0.25)))

    def landed(self, x: float, w: int, gain: float = 1.0) -> None:
        """A comment landed at column x: a soft rising arpeggio (several: one after another)."""
        start = max(self.t + int(0.05 * SR), self.last_chime + int(0.35 * SR))
        if start - self.t > 3 * SR:  # a burst: don't pile them up
            return
        self.last_chime = start
        self.activity = min(1.0, self.activity + 0.35 * gain)  # a comment: the tune livens up
        self._landing((start - self.t) / SR, x / max(1, w - 1) * 1.4 - 0.7, gain)

    def _landing(self, at_s: float, pan: float, gain: float) -> None:
        """A comment's sound, at_s from now: the chime."""
        for j, f in enumerate(CHIME):
            self._mix(self._note(("chime", f), f, 2.5, 0.8), 0.04 * gain, at_s + j * 0.09, pan)

    def set_phase(self, phase: str) -> None:
        was, self.phase = self.phase, phase
        if was is None or was == phase:
            return
        if was == CONTESTED and phase == ALIVE:  # saved
            self._saved()
        if phase == DIED:
            self._died()
        self.fast_until = self.t + int(FAST_S * SR)

    def _saved(self) -> None:
        """A comment saved it: a warm chord."""
        for j, f in enumerate(SAVED):
            note = self._note(("saved", f), f, 4.0, 1.6, attack=0.15, harmonics=((1, 1.0), (2, 0.15)))
            self._mix(note, 0.035, 0.05 + j * 0.05)

    def _died(self) -> None:
        """It died: the monitor flatlines, one long fading tone."""
        tt = np.arange(int(6 * SR)) / SR
        tone = 0.03 * np.minimum(1, tt / 0.05) * np.clip((6 - tt) / 3, 0, 1) * np.sin(2 * np.pi * 880 * tt)
        self._mix((tone.astype(np.float32), None), 1 / 0.75, 0.05, reverb=False)

    def chord(self, t: int | None = None) -> tuple[float, tuple]:
        """(root, notes) the bed is heading for at sample t."""
        t = self.t if t is None else t
        if self.phase in HOLD:
            return HOLD[self.phase]
        return PROGRESSION[int(t / SR / CHORD_S) % len(PROGRESSION)]

    # -------------------------------------------------------------- the bed
    def _bed(self, out: np.ndarray, t0: int, n: int) -> None:
        """Mix the next n samples of the low chords into `out`, every voice easing
        toward the chord of the moment (silent once it has died)."""
        target = {}
        if self.phase != DIED:
            root, notes = self.chord(t0)
            target = {("root", root): 1.0, **{("note", f): 1.0 for f in notes}}
        k = (EASE_FAST if t0 < self.fast_until else EASE_SLOW) * n / (SR / 10)
        t = (t0 + np.arange(n)) / SR
        ramp = np.linspace(0, 1, n, endpoint=False)
        for key in set(self.bed) | set(target):
            kind, f = key
            g0 = self.bed.get(key, 0.0)
            g1 = g0 + (target.get(key, 0.0) - g0) * min(1.0, k)
            self.bed[key] = g1
            if g0 < 1e-4 and g1 < 1e-4:
                self.bed.pop(key)
                continue
            w = 2 * np.pi * f * t
            tone = np.sin(w) + 0.5 * np.sin(w * 1.0025)  # a slightly detuned twin: a slow, warm beat
            if kind == "root":
                tone += 0.35 * np.sin(2 * w)  # its octave, so small speakers carry it
            swell = 0.65 + 0.35 * np.sin(2 * np.pi * (0.025 + (f % 7) * 0.007) * t + f) ** 2
            out += (BED[kind] * self.BED_GAIN * (g0 + (g1 - g0) * ramp) * swell * tone).astype(np.float32)

    # -------------------------------------------------------------- output
    def chunk(self, n: int) -> bytes:
        """The next n samples, as 16-bit stereo PCM (interleaved)."""
        t0 = self.t
        while self.phase in STEP and self.step_next < t0 + n:  # the music, an eighth at a time (none once it died)
            self._step((self.step_next - t0) / SR)
            self.step_next += int(STEP[self.phase] * SR)
            self.step_k += 1
        out = self.buf[:, :n].copy()
        self.buf[:, :-n] = self.buf[:, n:]
        self.buf[:, -n:] = 0
        self._bed(out, t0, n)
        if self.phase != DIED and self.fire is not None:  # the fire, while it lives (the zen garden has none)
            idx = (t0 + np.arange(n)) % self.fire.shape[1]
            out += self.AMBIENT_LEVEL * self.fire[:, idx]
        self.t += n
        pcm = np.tanh(DRIVE * out)
        return (pcm.T * 32767).astype("<i2").tobytes()


# ------------------------------------------------------------------ the zen garden's palette
# The zen sand v2 Shorts' sounds (proto finish_zen_v2.py, zen_short.py), for the zen garden look: the same music made
# from the board (the bar-by-bar melody seeded by the board, the bed, the phase moods), played in other timbres. No
# noise-based sounds at all (the owner, Dec 9: no breeze, no sand "shh", no swish): struck tones only.
ZEN_CHIMES = (1174.66, 1318.51, 1479.98, 1760.0, 1975.53, 2349.32)  # v2's wind chimes: D major pentatonic, high
ZEN_CHIME_EVERY = (28.0, 60.0)  # s between wind-chime clusters (spaced well apart), and never right after a landing
ZEN_BELL = 293.66  # v2's temple bell (D4) where a comment lands
BELL_PARTIALS = ((1, 1.0), (1.003, 0.6), (2.0, 0.35), (2.76, 0.25), (5.4, 0.08))  # its ring: a slow beat, inharmonic
BOWL_PARTIALS = ((1, 1.0), (1.004, 0.5), (2.71, 0.16), (5.2, 0.04))  # a singing bowl: warm, a slow beat
CHIME_PARTIALS = ((1, 1.0), (2.76, 0.45), (5.4, 0.22), (8.93, 0.08))


def _partials(f0: float, dur: float, partials, attack: float, tau: float) -> np.ndarray:
    """A struck tone of inharmonic partials (bells, bowls, chimes, toks), as v2's bell(): each partial dies away faster
    the higher it is. Unit-ish level, float32."""
    t = np.arange(int(dur * SR)) / SR
    x = sum(a * np.sin(2 * np.pi * f0 * k * t + k) * np.exp(-t / (tau / k ** 0.6)) for k, a in partials)
    return (x * np.minimum(1, t / attack)).astype(np.float32)


class ZenSoundtrack(Soundtrack):
    """The zen garden palette (STREAM_LOOK=zen): the melody on a soft handpan over the warm bed (SWELLS: with slow
    singing-bowl swells for the broken chord), a soft wind-chime cluster now and then, soft stone toks for births (the
    same voices, pitches and levels as the sweater's notes; deaths are silent), and where a comment lands its stones'
    toks and v2's temple bell; a warm bowl chord on a save; a low bowl fading out when it dies. Wintery and calm,
    nothing with a beat, no noise."""
    SWELLS = False  # True: the broken chord as slow singing-bowl swells; False (the owner's pick, Dec 10): the handpan over the bed alone
    MELODY_GAIN, ARP_GAIN = 0.88, 0.93  # the handpan and the bowls against the celesta and piano (equal loudness)
    SOLO_GAIN = 0.95  # the handpan without the swells (with the fuller bed below: the same loudness as the others)
    SOLO_BED = 1.8  # ... and the bed under it fuller, so the music doesn't dip between handpan notes

    @property
    def BED_GAIN(self) -> float:  # noqa: N802 - Soundtrack's class constant, as a property here
        return 1.0 if self.SWELLS else self.SOLO_BED
    TOK_GAIN = 3.2  # the toks against the births' notes they replace (peaks matched)
    CHIME_LEVEL = 0.0075

    def __init__(self, seed: int = 3):
        super().__init__(seed)
        self.chime_rng = np.random.default_rng(seed + 100)  # (its own: the cells' voices keep theirs)
        self.chime_next = int(self.chime_rng.uniform(*ZEN_CHIME_EVERY) * SR)

    # the timbres
    def _celesta(self, f: float):  # the melody: a soft handpan (an octave and a compound fifth over it, a faint tine)
        return self._note(("hp", round(f, 2)), f, 2.6, 0.62, attack=0.006,
                          harmonics=((1, 1.0), (2, 0.3), (3, 0.1), (5.04, 0.03)))

    def _piano(self, f: float):  # the broken chord: slow singing-bowl swells, no attack to make a beat
        return self._note(("bowl", round(f, 2)), f, 3.4, 1.1, attack=0.22,
                          harmonics=((1, 1.0), (1.004, 0.45), (2.71, 0.1)))

    def _step(self, at_s: float) -> None:
        j = self.step_k % 8
        if j == 0:
            self._new_bar()
            self.activity *= 0.9
        if self.SWELLS:
            root, notes = self.chord(self.t - int(10 * SR))
            voices = (root * 2, *[f * 2 for f in notes[:3]])
            f = voices[ARP_ORDER[j] % len(voices)]
            self._mix(self._piano(f), ARP * self.ARP_GAIN * (1.15 if j == 0 else 1.0), at_s, pan=(-0.3, 0.3)[j % 2])
        k = self.bar[j] if j < len(self.bar) else None
        if k is not None:
            g = self.MELODY_GAIN if self.SWELLS else self.SOLO_GAIN
            loud = MELODY * g * (0.85 + 0.3 * self.activity) * (1.15 if j == 0 else 1.0)
            self._mix(self._celesta(self._scale()[k]), loud, at_s, pan=0.1)

    def _fire(self):
        return None  # no ambience: no breeze, no fire

    def _struck(self, key, f0, dur, partials, attack, tau):
        if key not in self._notes:
            dry = _partials(f0, dur, partials, attack, tau)
            pad = np.concatenate([dry, np.zeros(int(2.5 * SR), np.float32)])
            self._notes[key] = (pad, ex._reverb(np.stack([pad, pad])))
        return self._notes[key]

    def _tok(self, f: float):
        """A small stone set down on stone: a soft click (1500-2100 Hz, by pitch) and a short body at f; with the
        reverb. Two sine partials each: no noise."""
        key = ("tok", round(f, 2))
        if key not in self._notes:
            fc = 1500 + 600 * np.clip((f - 220) / 660, 0, 1)
            dry = (0.17 * _partials(fc, 0.25, ((1, 1.0), (1.73, 0.5)), 0.0012, 0.018)  # (a soft touch: no snap)
                   + 0.12 * _partials(f, 0.25, ((1, 1.0), (2.0, 0.12)), 0.002, 0.035)) / 0.3
            pad = np.concatenate([dry, np.zeros(int(2.0 * SR), np.float32)])
            self._notes[key] = (pad, ex._reverb(np.stack([pad, pad])))
        return self._notes[key]

    def _cell_note(self, kind: str, f: float):
        return self._tok(f)

    def _voices(self, cells, kind, notes, max_k, lo, hi, delay, h, w) -> None:
        if kind == "born":  # births tok; deaths are silent (they still liven the tune: generation's activity)
            super()._voices(cells, kind, notes, max_k, lo * self.TOK_GAIN, hi * self.TOK_GAIN, delay, h, w)

    def _landing(self, at_s: float, pan: float, gain: float) -> None:
        """A comment lands: its stones' toks, then v2's temple bell. Nothing else."""
        for j, f in enumerate((ex.NOTES[7], ex.NOTES[5], ex.NOTES[8])):
            self._mix(self._tok(f), 0.045 * gain, at_s + j * 0.045, pan + (j - 1) * 0.15)
        bell = self._struck(("bell",), ZEN_BELL, 7.0, BELL_PARTIALS, 0.008, 3.2)
        self._mix(bell, 0.042 * gain, at_s + 0.14, pan * 0.5)

    def _saved(self) -> None:
        """A comment saved it: a warm chord of singing bowls, struck softly one after another."""
        for j, f in enumerate(SAVED):
            self._mix(self._struck(("savebowl", f), f, 7.0, BOWL_PARTIALS, 0.25, 2.6), 0.024, 0.05 + j * 0.12)

    def _died(self) -> None:
        """It died: one low bowl, fading out over six seconds (no reverb wash: it goes still)."""
        tt = np.arange(int(6 * SR)) / SR
        x = sum(a * np.sin(2 * np.pi * 220.0 * k * tt) for k, a in ((1, 1.0), (1.003, 0.6), (2.0, 0.18)))
        tone = 0.045 * np.minimum(1, tt / 0.08) * np.clip((6 - tt) / 4, 0, 1) * x / 1.6  # (as loud as the flatline)
        self._mix((tone.astype(np.float32), None), 1 / 0.75, 0.05, reverb=False)

    def _chimes(self, t0: int, n: int) -> None:
        """Now and then, while it lives, a soft cluster of wind chimes (1-3 notes), well apart and never on top of a
        landing."""
        if self.chime_next >= t0 + n:
            return
        at = max(self.chime_next, t0)
        self.chime_next = at + int(self.chime_rng.uniform(*ZEN_CHIME_EVERY) * SR)
        if self.phase == DIED or self.phase is None or at - self.last_chime < 4 * SR:
            return
        k = int(self.chime_rng.integers(1, 4))
        for j, idx in enumerate(self.chime_rng.choice(len(ZEN_CHIMES), k, replace=False)):
            f = ZEN_CHIMES[int(idx)]
            note = self._struck(("windchime", f), f, 3.0, CHIME_PARTIALS, 0.003, 0.85)
            amp = self.CHIME_LEVEL * self.chime_rng.uniform(0.7, 1.0)
            when = (at - t0) / SR + j * self.chime_rng.uniform(0.09, 0.2)
            self._mix(note, amp, when, self.chime_rng.uniform(-0.7, 0.7))

    def chunk(self, n: int) -> bytes:
        self._chimes(self.t, n)
        return super().chunk(n)

    def warm(self) -> None:
        for o in (-1, 0, 1):
            for st in MAJOR:
                self._celesta(440.0 * 2 ** ((st + 12 * o) / 12))
        if self.SWELLS:
            for root, notes in PROGRESSION:
                for f in (root, *notes[:3]):
                    self._piano(f * 2)
        for f in ex.NOTES:
            self._tok(f)
        self._struck(("bell",), ZEN_BELL, 7.0, BELL_PARTIALS, 0.008, 3.2)
        for f in ZEN_CHIMES:
            self._struck(("windchime", f), f, 3.0, CHIME_PARTIALS, 0.003, 0.85)
        for f in SAVED:
            self._struck(("savebowl", f), f, 7.0, BOWL_PARTIALS, 0.25, 2.6)


def make(look: str) -> Soundtrack:
    """The stream's sound for its look: the zen garden's palette for "zen", the cozy sweater's for the others."""
    return ZenSoundtrack() if look == "zen" else Soundtrack()
