"""The music of the README video: drums, bass, hand percussion and a short synth riff.

Every sound is computed here, without samples or recordings, so there is nothing to
license. 14 bars at 116 BPM fit exactly between the first reminder (26.8 s) and the
dashboard (55.8 s), so the beat drops on both. Used by make_video.py; if its timing
changes, change START and BAR too.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, fftconvolve, sosfilt

SR, LEN = 48000, 75.9  # sample rate, seconds
BAR = 29 / 14
BEAT = BAR / 4
START = 26.8 - 13 * BAR
N = round(LEN * SR)
rng = np.random.default_rng(11)


def at(bar, beat=0.0):
    s = round(beat * 4)  # a little swing on the off 16ths
    return max(
        START
        + (bar * 4 + beat + (0.035 if s % 2 and abs(s - beat * 4) < 0.01 else 0))
        * BEAT,
        0.01,
    )


def T(sec):
    return np.arange(round(sec * SR)) / SR


def filt(x, hz, kind, order=2):
    return sosfilt(butter(order, hz, kind, fs=SR, output="sos"), x, axis=0)


def noise(sec):
    return rng.standard_normal(round(sec * SR))


def edge(x, ms=2):
    n = round(ms * SR / 1000)
    x[-n:] = (x[-n:].T * np.linspace(1, 0, n)).T
    return x


# ---------------- sounds ----------------
def kick():
    t = T(0.42)
    f = 46 + 150 * np.exp(-t / 0.022) + 40 * np.exp(-t / 0.07)
    x = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.15) + 0.25 * filt(
        noise(0.42), 3000, "high"
    ) * np.exp(-t / 0.004)
    return edge(np.tanh(x * 1.9))


def clap():
    t = T(0.3)
    e = sum(
        np.where(t >= d, np.exp(-(t - d) / 0.007), 0) for d in (0, 0.011, 0.022)
    ) + 1.1 * np.where(t >= 0.03, np.exp(-(t - 0.03) / 0.065), 0)
    return edge(filt(noise(0.3), (900, 7500), "band") * e)


def snare():
    t = T(0.18)
    return edge(
        filt(noise(0.18), 1500, "high") * np.exp(-t / 0.05)
        + 0.7 * np.sin(2 * np.pi * 195 * t) * np.exp(-t / 0.04)
    )


def hat(d):
    t = T(d * 5)
    return edge(filt(noise(d * 5), 7500, "high", 4) * np.exp(-t / d))


def shake():
    t = T(0.09)
    return edge(
        filt(noise(0.09), (4500, 11000), "band")
        * np.minimum(t / 0.012, 1)
        * np.exp(-t / 0.022)
    )


def rim():
    t = T(0.08)
    return edge(
        (np.sin(2 * np.pi * 1750 * t) + 0.7 * np.sin(2 * np.pi * 830 * t))
        * np.exp(-t / 0.011)
    )


def drum(f0, bend, d, slap=0):  # hand drum: a pitched skin with a short slap
    t = T(d * 6)
    f = f0 * (1 + bend * np.exp(-t / 0.012))
    return edge(
        np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / d)
        + slap * filt(noise(d * 6), (1200, 5000), "band") * np.exp(-t / 0.012)
    )


def bass(key, sec):
    f = 440 * 2 ** ((key - 69) / 12)
    t = T(sec + 0.04)
    x = np.sin(2 * np.pi * f * t) + sum(
        (0.9 / k) * np.exp(-t * k * 1.6) * np.sin(2 * np.pi * f * k * t)
        for k in range(2, 14)
    )
    return edge(
        np.tanh(x * 1.5)
        * np.minimum(t / 0.004, 1)
        * np.where(t > sec, np.exp(-(t - sec) / 0.012), 1)
    )


def saw(f, t, bright, decay, ph=0):
    """Saw-like tone whose bright part fades, like a synth filter closing."""
    return sum(
        np.sin(2 * np.pi * f * k * t + ph * k) / k * np.exp(-t * k * decay)
        for k in range(1, min(bright, int(11000 / f)) + 1)
    )


def pluck(key, sec):
    f = 440 * 2 ** ((key - 69) / 12)
    t = T(sec + 0.25)
    env = np.minimum(t / 0.002, 1) * np.exp(-t / 0.16)
    return edge(
        np.stack(
            [
                saw(f * d, t, 16, 1.1) + 0.6 * saw(f / 2 * d, t, 20, 1.0)
                for d in (0.9955, 1.0045)
            ],
            1,
        )
        * env[:, None]
    )


def chord(keys, sec, bright, decay, attack=0.004):
    t = T(sec + 0.06)
    out = np.zeros((len(t), 2))
    for k in keys:
        f = 440 * 2 ** ((k - 69) / 12)
        for c, ds in ((0, (0.993, 1.002)), (1, (0.998, 1.007))):
            for d in ds:
                out[:, c] += saw(f * d, t, bright, decay, rng.uniform(0, 6))
    return edge(
        out
        * (np.minimum(t / attack, 1) * np.where(t > sec, np.exp(-(t - sec) / 0.02), 1))[
            :, None
        ]
    )


class Track:
    def __init__(self, db, send=0, ducked=0.0, pan=0.0):
        self.x, self.db, self.send, self.ducked, self.pan, self.n = (
            np.zeros((N + SR * 4, 2)),
            db,
            send,
            ducked,
            pan,
            0,
        )

    def add(self, t, s, v=1.0):
        s = (
            np.stack([s * (1 - max(self.pan, 0)), s * (1 + min(self.pan, 0))], 1)
            if s.ndim == 1
            else s
        )
        i = round(t * SR)
        self.x[i : i + len(s)] += s * v
        self.n += 1


def write(path: Path) -> None:
    """Compose the track, mix it and save it as a WAV file."""
    tr = {
        "kick": Track(-12),
        "clap": Track(-6.5, 0.12),
        "snare": Track(-12, 0.15),
        "hat": Track(-15.5, 0.03, pan=0.2),
        "open": Track(-15, 0.05, pan=-0.15),
        "shaker": Track(-19, 0.04, pan=0.35),
        "rim": Track(-14, 0.2, pan=-0.35),
        "low": Track(-13, 0.12, pan=0.15),
        "high": Track(-11, 0.16, pan=-0.25),
        "bass": Track(-17.5, 0, 0.75),
        "riff": Track(-7.5, 0.22, 0.25),
        "stab": Track(-12.5, 0.2, 0.6),
        "pad": Track(-19, 0.25, 0.85),
        "fx": Track(-13, 0.3),
    }
    K, C, S, R = kick(), [clap() for _ in range(4)], [snare() for _ in range(4)], rim()
    H, O, SH = [hat(0.022) for _ in range(6)], hat(0.11), [shake() for _ in range(6)]
    LO, MID, HI, SLAP = (
        drum(123.5, 0.5, 0.10, 0.2),
        drum(246, 0.10, 0.07, 0.3),
        drum(369, 0.08, 0.045, 0.4),
        drum(494, 0.1, 0.02, 1.3),
    )  # B, B, F#, B

    def pick(xs):
        return xs[rng.integers(len(xs))]

    def v(x):
        return x * rng.uniform(0.88, 1.08)

    CH = {
        "Bm": (35, (59, 62, 66)),
        "G": (31, (59, 62, 67)),
        "D": (38, (57, 62, 66)),
        "A": (33, (57, 61, 64)),
    }
    LOOP = ["Bm", "G", "D", "A"]
    RIFF = [
        (0, 78),
        (0.75, 78),
        (1.5, 76),
        (2.25, 74),
        (2.75, 76),
    ]  # a short question ...
    REPLY = {
        "G": [(0, 74), (0.75, 74), (1.5, 76), (2.25, 78)],
        "A": [(0, 76), (0.75, 76), (1.5, 73), (2.25, 76), (3, 81), (3.5, 78)],
    }
    intro, build, drop1, brk, drop2 = (
        range(4),
        range(4, 12),
        range(13, 25),
        (25, 26),
        range(27, 35),
    )

    for b in range(35):
        name = LOOP[(b - 13) % 4] if b >= 13 else LOOP[b % 4]
        if b == 12 or b == 26:
            name = "A"
        if b >= 27:
            name = LOOP[(b - 27) % 4]
        root, keys = CH[name]
        root += 12 if root < 33 else 0
        full, fill = b in drop1 or b in drop2, b in (12, 26)
        # drums
        if not fill and b != 25:
            for x in range(4):
                tr["kick"].add(at(b, x), K, 0.9 if b in intro else 1)
            if full and b % 2:
                tr["kick"].add(at(b, 3.75), K, 0.6)
            for x in (1, 3):
                tr["clap"].add(at(b, x), pick(C), v(0.6 if b in intro else 1))
        if b in build or full:
            for i in range(16):
                if i % 4 != 2:
                    tr["hat"].add(at(b, i / 4), pick(H), v(0.8 if i % 4 == 0 else 0.4))
            for x in range(4):
                tr["open"].add(at(b, x + 0.5), O, v(1 if full else 0.55))
            if b % 4 == 3:
                for i in range(6):
                    tr["hat"].add(
                        at(b, 3) + i * BEAT / 6, pick(H), 0.5 + 0.1 * i
                    )  # a roll into the next phrase
        if not fill:
            for i in range(16):
                tr["shaker"].add(
                    at(b, i / 4), pick(SH), v((0.9, 0.35, 0.6, 0.35)[i % 4])
                )
            for x in (0.75, 1.5, 2.75, 3.5):
                tr["rim"].add(at(b, x), R, v(0.9))
            # hand drums carry the groove, also through the break
            for x, s, vol in (
                (0, LO, 0.9),
                (0.75, MID, 0.7),
                (1.25, HI, 0.5),
                (1.5, LO, 0.8),
                (2.25, HI, 0.6),
                (2.5, MID, 0.9),
                (3, SLAP, 0.7),
                (3.25, HI, 0.6),
                (3.5, MID, 0.7),
                (3.75, HI, 0.5),
            ):
                tr["low" if s is LO else "high"].add(at(b, x), s, v(vol))
        if fill or b == 25:
            steps = 16 if fill else 8
            for i in range(steps):
                if not (b in (12, 26) and i >= 14):
                    tr["snare"].add(
                        at(b, i * 4 / steps),
                        pick(S),
                        (0.35 if b == 25 else 0.55) + 0.5 * i / steps,
                    )
            for x in (0, 1, 2):
                tr["kick"].add(at(b, x), K, 0.55)
            for x, s in (
                (0.75, MID),
                (1.5, LO),
                (2.25, HI),
                (2.5, MID),
                (3, SLAP),
                (3.25, HI),
            ):
                tr["high"].add(at(b, x), s, 0.8)
        # bass
        if b in build or full:
            for x, d, up, vol in (
                (0, 0.6, 0, 1),
                (0.75, 0.4, 0, 0.85),
                (1.5, 0.4, 0, 0.95),
                (2.25, 0.2, 12, 0.7),
                (2.5, 0.45, 0, 0.95),
                (3.25, 0.2, 12, 0.7),
                (3.5, 0.4, 7 if name in ("Bm", "D") else 0, 0.85),
            ):
                tr["bass"].add(
                    at(b, x), bass(root + up, d * BEAT), vol * (1 if full else 0.8)
                )
        # riff, chords
        if b >= 2 and b != 12 and not (b in build and b < 8 and b % 2 == 0 and b != 4):
            for x, k in REPLY.get(name, RIFF):
                tr["riff"].add(at(b, x), pluck(k, 0.3), v(1 if full else 0.6))
            if b in drop2:
                for x, k in REPLY.get(name, RIFF):
                    tr["riff"].add(at(b, x), pluck(k + 12, 0.2), 0.35)
        if full:
            for x in (0.5, 1.25, 2.5, 3.25):
                tr["stab"].add(
                    at(b, x), chord([k + 12 for k in keys], 0.13, 12, 1.5), v(1)
                )
            tr["pad"].add(at(b), chord(keys, BAR - 0.02, 8, 0.1, 0.05), 1)
        elif b in build:
            tr["pad"].add(at(b), chord(keys, BAR - 0.02, 5, 0.1, 0.05), 0.7)

    for b, bars in ((12, 1), (25, 2)):  # rising noise, then a hit
        t = T(bars * BAR)
        p = t / t[-1]
        n = noise(bars * BAR)[: len(t)]
        up = sum(
            filt(n, (f, f * 1.8), "band") * np.exp(-(((p - c) / 0.22) ** 2))
            for f, c in (
                (500, 0.1),
                (1100, 0.35),
                (2400, 0.6),
                (5000, 0.85),
                (9000, 1.0),
            )
        )
        tr["fx"].add(at(b), edge(up * p**1.6), 1.2)
    for b in (13, 27, 35):
        t = T(2.4)
        tr["fx"].add(
            at(b), edge(filt(noise(2.4), 3500, "high") * np.exp(-t / 0.55)), 0.9
        )
        tr["kick"].add(at(b), K, 0.3)
    tr["kick"].add(at(35), K, 0.8)
    tr["clap"].add(at(35), C[0], 1)
    tr["bass"].add(at(35), bass(35, 1.6) * np.exp(-T(1.64) / 0.7), 1.1)
    tr["stab"].add(
        at(35),
        chord((71, 74, 78, 83), 1.5, 12, 1.0) * np.exp(-T(1.56) / 0.5)[:, None],
        1.4,
    )
    for i, s in enumerate((MID, HI, LO)):
        tr["low"].add(at(35, 0.75 * (i + 1)), s, 0.7 - 0.15 * i)

    # ---------------- mix ----------------
    duck = np.ones(N)
    for b in range(35):
        if b in brk or b == 12:
            continue
        for x in range(4):
            i, n = round(at(b, x) * SR), round(0.30 * SR)
            seg = duck[i : i + n]
            duck[i : i + n] = np.minimum(seg, (np.linspace(0, 1, n) ** 0.8)[: len(seg)])

    def leveled(x, db):
        w = SR // 20
        e = np.abs(x[: len(x) // w * w]).max(1).reshape(-1, w).max(1)
        e = e[e > e.max() * 0.08]
        return x / np.percentile(e, 90) * 10 ** (db / 20)

    cut = {
        "clap": 300,
        "snare": 180,
        "rim": 400,
        "high": 130,
        "low": 60,
        "riff": 220,
        "stab": 280,
        "pad": 200,
        "fx": 250,
    }
    n = round(1.3 * SR)
    ir = filt(
        rng.standard_normal((n, 2)) * np.exp(-np.arange(n) / SR / 0.26)[:, None],
        6500,
        "low",
    )
    ir = np.concatenate([np.zeros((round(0.012 * SR), 2)), ir])
    ir /= np.sqrt((ir**2).sum(0))
    dry, wet = np.zeros((N, 2)), np.zeros((N, 2))
    for name, k in tr.items():
        x = k.x[:N]
        assert k.n and np.abs(x).max() > 0, f"{name} is silent"
        if name in cut:
            x = filt(x, cut[name], "high")
        x = leveled(x, k.db)
        if name == "riff":  # a dotted echo, left then right
            for i, g in ((1, 0.34), (2, 0.18)):
                d = round(0.75 * i * BEAT * SR)
                x[d:] += (x[:-d][:, ::-1] if i % 2 else x[:-d]) * g
        x = x * (1 - k.ducked * (1 - duck))[:, None]
        dry += x
        wet += x * k.send
    wet = np.stack([fftconvolve(wet[:, c], ir[:, c])[:N] for c in (0, 1)], 1)
    mix = filt(dry + filt(wet, 300, "high"), 30, "high")
    mix *= (np.clip((LEN - 0.1 - np.arange(N) / SR) / 1.8, 0, 1) ** 1.2)[:, None]
    mix = np.tanh(mix / np.percentile(np.abs(mix).max(1), 99.7) * 1.05) * 0.8
    wavfile.write(path, SR, mix.astype(np.float32))
