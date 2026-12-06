"""The live stream's sound: the Shorts' sound design (explainer.soundtrack),
made while the stream runs, one video frame's worth at a time.

- when a generation turns (every 2 minutes): born cells play soft high notes and
  dying cells soft low ones, a few real cells each (pitch: height on the board,
  pan: left-right); more cells, more notes and a little louder
- a chime where a comment lands, a warm chord when a comment saves it
- a soft pulse that follows the phase: knitting needles clicking (the sweater look,
  as the sweater Shorts), steady while it's alive, quicker when a comment has broken
  its loop, slower and lower while it's stuck; dying is one long fading tone
- a very quiet fireplace under it all while it lives (the cozy sweater sound)
- a melody: the board read like a music-box roll, one column a beat; the live cells in
  that column pick its notes (in a major pentatonic, minor while it's stuck), so an
  empty stretch rests and every birth or comment changes the tune a little; busier
  boards and fresh comments add a harmony note and a grace note; now and then a soft
  high twinkle, like snow. Quicker when a comment broke the loop, slower when stuck
- underneath, a low bed of slow chords. While it's alive it drifts through a
  calm progression (a chord every CHORD_S, each fading into the next); stuck or
  contested, it moves within seconds to one darker chord and holds it
The notes go through the same soft reverb as the Shorts'. Notes are rendered
once (with their reverb tails) and mixed in ahead of time.
"""

from __future__ import annotations

import numpy as np

import explainer as ex
from universe import ALIVE, CONTESTED, DIED, FLATLINING

SR = ex.SR  # 48 kHz, as the Shorts
LOW = [f / 2 for f in ex.NOTES[:6]]  # A2..A3, for deaths
PULSE = {ALIVE: (1.0, 1.5, 0.05), CONTESTED: (1.08, 0.9, 0.055), FLATLINING: (0.8, 2.2, 0.05)}  # (needle pitch, gap s, level)
FIRE_LEVEL, FIRE_S = 0.0024, 23.0  # the fireplace: a soft loop, made once
BEAT = {ALIVE: 0.75, CONTESTED: 0.45, FLATLINING: 1.1}  # the melody's beat: two to each pair of needle clicks
MAJOR, MINOR = (0, 2, 4, 7, 9), (0, 3, 5, 7, 10)  # pentatonics on A
MELODY = 0.019  # a melody note's level (the harmony a little under it)
PULSE_LEVEL = 0.5  # with DRIVE below: it never stops, but the owner wanted it a little more present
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
    def __init__(self, seed: int = 3):
        self.rng = np.random.default_rng(seed)
        self.buf = np.zeros((2, int(AHEAD_S * SR)), np.float32)  # what is still to be played
        self.t = 0  # samples made so far
        self.next_pulse = int(0.8 * SR)
        self.phase: str | None = None
        self.bed: dict = {}  # (kind, freq) -> gain now
        self.fast_until = 0  # sample: until then the bed follows the phase quickly
        self.last_chime = -SR
        self._notes: dict = {}
        self.fire = self._fire()
        self.board: np.ndarray | None = None  # the board the melody reads (set_board)
        self.beat_next, self.beat_k = int(0.6 * SR), 0
        self.activity = 0.0  # 0..1: how busy the board has been lately (births, deaths, comments)

    def set_board(self, grid: np.ndarray | None) -> None:
        """The board the melody reads from now on (the live one, or the past while it replays)."""
        self.board = grid

    def _celesta(self, f: float):
        return self._note(("cel", round(f, 2)), f, 1.8, 0.45, attack=0.004,
                          harmonics=((1, 1.0), (2, 0.06), (4, 0.16), (6, 0.03)))

    def _scale(self) -> list[float]:
        steps = MINOR if self.phase == FLATLINING else MAJOR
        return [440.0 * 2 ** ((st + 12 * o) / 12) for o in (-1, 0, 1) for st in steps]  # A3 .. G#6-ish, 15 notes

    def _beat(self, at_s: float) -> None:
        """One beat of the melody: the next column of the board."""
        g = self.board
        h, w = g.shape
        col = self.beat_k % w
        rows = np.nonzero(g[:, col])[0]
        self.activity *= 0.97
        if self.rng.random() < 0.06 + 0.1 * self.activity:  # a twinkle, like snow
            sc = self._scale()
            self._mix(self._celesta(sc[-1 - int(self.rng.integers(0, 3))]), 0.35 * MELODY, at_s + 0.5 * BEAT[self.phase],
                      pan=float(self.rng.uniform(-0.8, 0.8)))
        if not len(rows):
            return  # an empty column: a rest
        sc = self._scale()
        def pitch(y):  # high on the board, high in pitch (the top 2/3 of the range for the tune)
            return sc[5 + min(9, int((h - 1 - y) / h * 10))]
        pan = col / max(1, w - 1) * 1.2 - 0.6
        loud = MELODY * (0.75 + 0.5 * self.activity) * min(1.0, 0.6 + 0.1 * len(rows))
        self._mix(self._celesta(pitch(rows.min())), loud, at_s, pan)
        if len(rows) > 1 and self.activity > 0.25:  # busier: a harmony note under it
            self._mix(self._celesta(sc[min(9, int((h - 1 - rows.max()) / h * 10))]), 0.6 * loud, at_s, pan)
        if self.activity > 0.6:  # busier still: a grace note from the next column
            nxt = np.nonzero(g[:, (col + 1) % w])[0]
            if len(nxt):
                self._mix(self._celesta(pitch(nxt.min())), 0.5 * loud, at_s + 0.5 * BEAT[self.phase], pan)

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

    def _needles(self, pitch: float):
        """Two knitting needles clicking (dry, wet), cached: a soft wooden tick, then its partner."""
        key = ("needles", pitch)
        if key not in self._notes:
            r = np.random.default_rng(int(pitch * 100))
            n = int(0.25 * SR)
            dry = np.zeros(n, np.float32)
            for at, amp in ((0.0, 1.0), (0.085, 0.7)):  # tick ... tock
                k = int(0.04 * SR)
                t = np.arange(k) / SR
                body = (np.sin(2 * np.pi * 1250 * pitch * t) * 0.5 + np.sin(2 * np.pi * 2050 * pitch * t) * 0.15) * np.exp(-t / 0.007)
                knock = np.sin(2 * np.pi * 360 * pitch * t) * np.exp(-t / 0.014) * 0.8  # wooden needles: more knock than ping
                noise = np.convolve(r.standard_normal(k), np.ones(6) / 6, "same") * np.exp(-t / 0.002) * 0.2
                tick = (body + knock + noise) * np.minimum(1.0, t / 0.0015)  # (a 1.5 ms onset: no hard click)
                i = int(at * SR)
                dry[i:i + k] += amp * tick.astype(np.float32)
            dry /= np.abs(dry).max() + 1e-9
            pad = np.concatenate([dry, np.zeros(int(2.5 * SR), np.float32)])
            self._notes[key] = (pad, ex._reverb(np.stack([pad, pad])))
        return self._notes[key]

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
        for pitch, _, _ in PULSE.values():
            self._needles(pitch)
        for o in (-1, 0, 1):  # the major tune (the minor one, while stuck, renders as it's first needed)
            for st in MAJOR:
                self._celesta(440.0 * 2 ** ((st + 12 * o) / 12))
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
        self._voices(born, "born", ex.NOTES, 5, 0.035 * gain, 0.075 * gain, 0.05, h, w)
        self._voices(died, "died", LOW, 3, 0.03 * gain, 0.06 * gain, 0.19, h, w)  # a beat after the births

    def _voices(self, cells, kind, notes, max_k, lo, hi, delay, h, w) -> None:
        count = len(cells)
        if not count:
            return
        k = int(np.clip(np.ceil(np.log2(count + 1) / 1.6), 1, max_k))  # 1 cell: 1 note ... ~250: 5
        loud = lo + (hi - lo) * min(1.0, np.log2(count + 1) / 8)
        picks = cells[self.rng.choice(count, size=k, replace=False)]
        for j, (y, x) in enumerate(sorted(picks.tolist(), key=lambda p: -p[0])):  # lowest on the board first
            f = notes[min(len(notes) - 1, int((h - 1 - y) / h * len(notes)))]
            note = self._note((kind, f), f, *((2.0, 0.55) if kind == "born" else (1.0, 0.25)))
            self._mix(note, loud / np.sqrt(k), delay + j * 0.055, pan=x / max(1, w - 1) * 1.4 - 0.7)

    def landed(self, x: float, w: int, gain: float = 1.0) -> None:
        """A comment landed at column x: a soft rising arpeggio (several: one after another)."""
        start = max(self.t + int(0.05 * SR), self.last_chime + int(0.35 * SR))
        if start - self.t > 3 * SR:  # a burst: don't pile them up
            return
        self.last_chime = start
        self.activity = min(1.0, self.activity + 0.35 * gain)  # a comment: the tune livens up
        pan = x / max(1, w - 1) * 1.4 - 0.7
        for j, f in enumerate(CHIME):
            self._mix(self._note(("chime", f), f, 2.5, 0.8), 0.04 * gain, (start - self.t) / SR + j * 0.09, pan)

    def set_phase(self, phase: str) -> None:
        was, self.phase = self.phase, phase
        if was is None or was == phase:
            return
        if was == CONTESTED and phase == ALIVE:  # saved
            for j, f in enumerate(SAVED):
                note = self._note(("saved", f), f, 4.0, 1.6, attack=0.15, harmonics=((1, 1.0), (2, 0.15)))
                self._mix(note, 0.035, 0.05 + j * 0.05)
        if phase == DIED:  # the monitor flatlines
            tt = np.arange(int(6 * SR)) / SR
            tone = 0.03 * np.minimum(1, tt / 0.05) * np.clip((6 - tt) / 3, 0, 1) * np.sin(2 * np.pi * 880 * tt)
            self._mix((tone.astype(np.float32), None), 1 / 0.75, 0.05, reverb=False)
        self.next_pulse = max(self.next_pulse, self.t + int(0.4 * SR))
        self.fast_until = self.t + int(FAST_S * SR)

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
            out += (BED[kind] * (g0 + (g1 - g0) * ramp) * swell * tone).astype(np.float32)

    # -------------------------------------------------------------- output
    def chunk(self, n: int) -> bytes:
        """The next n samples, as 16-bit stereo PCM (interleaved)."""
        t0 = self.t
        p = PULSE.get(self.phase or ALIVE) if self.phase != DIED else None
        while p and self.next_pulse < t0 + n:
            pitch, gap, amp = p
            tick = self._needles(pitch)
            at = (self.next_pulse - t0) / SR
            self._mix((tick[0], tick[1]), amp * PULSE_LEVEL * 0.5, at, reverb=True)  # half into the room
            self._mix((tick[0], None), amp * PULSE_LEVEL / 0.75, at, reverb=False)  # and the needles themselves
            self.next_pulse += int(gap * SR)
        while self.board is not None and self.phase in BEAT and self.beat_next < t0 + n:
            self._beat((self.beat_next - t0) / SR)
            self.beat_next += int(BEAT[self.phase] * SR)
            self.beat_k += 1
        out = self.buf[:, :n].copy()
        self.buf[:, :-n] = self.buf[:, n:]
        self.buf[:, -n:] = 0
        self._bed(out, t0, n)
        if self.phase != DIED:  # the fire, while it lives
            idx = (t0 + np.arange(n)) % self.fire.shape[1]
            out += FIRE_LEVEL * self.fire[:, idx]
        self.t += n
        pcm = np.tanh(DRIVE * out)
        return (pcm.T * 32767).astype("<i2").tobytes()
