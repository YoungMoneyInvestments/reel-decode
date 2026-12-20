"""Local listening cues from the mono samples already used to align two edits.

Edge times use the clock of the one file they belong to. All other times start
at the matched in-points, as in the caption viewer. A cue is a place to listen,
never a claim that an edit lost a word.
"""
from __future__ import annotations

from itertools import groupby

import numpy as np

RATE = 4000
WINDOW = 160  # 40 ms
MIN_SAMPLES = 2 * WINDOW
KINDS = ("", "reference_quieter", "ours_quieter", "different")


def _changes(a, b, overlap):
    # Some encoders drop audio before the last picture. Retain that gap,
    # but never compare audio-only padding beyond both playable movies.
    length = min(int(overlap * RATE + 1e-6), max(len(a), len(b)))
    if length < MIN_SAMPLES:
        return []
    padded = ((length + WINDOW - 1) // WINDOW) * WINDOW

    def blocks(x):
        y = x[:length]
        if not np.isfinite(y).all():
            raise ValueError("Non-finite samples in the recording.")
        return np.pad(y, (0, padded - len(y))).reshape(-1, WINDOW)

    x, y = blocks(a), blocks(b)
    power_x, power_y = [np.mean(z*z, axis=1) for z in (x, y)]
    loud = np.maximum(power_x, power_y)
    # Ignore very quiet passages (below -50 dBFS RMS). A large local level
    # drop matters even for correlated samples. An ordinary mix gain does not.
    active = loud >= 1e-5
    quiet_x = power_x <= power_y * .01
    quiet_y = power_y <= power_x * .01
    unlike = np.mean(x*y, axis=1) < .45 * np.sqrt(power_x * power_y)
    labels = np.select([active & quiet_x, active & quiet_y, active & unlike], [1, 2, 3], default=0)

    edits = []
    start = 0
    for label, frames in groupby(labels):
        end = min(length, start + WINDOW * sum(1 for _ in frames))
        if label and end - start >= MIN_SAMPLES:
            edits.append({"start": start / RATE, "end": end / RATE, "kind": KINDS[label]})
        start = end
    return edits


def scan(audio, points, clips):
    overlap = min(clip["duration"] - point for clip, point in zip(clips, points))
    edges = []
    for i, (clip, point) in enumerate(zip(clips, points)):
        if point >= MIN_SAMPLES / RATE:
            edges.append({"kind": "opening", "source": i, "start": 0, "end": point})
        end = round(point + overlap, 6)
        if clip["duration"] - end >= MIN_SAMPLES / RATE - 1e-8:
            edges.append({"kind": "ending", "source": i, "start": end, "end": clip["duration"]})

    x, y = (a[round(t * RATE):] for a, t in zip(audio, points))
    return {"points": points, "edges": edges, "changes": _changes(x, y, overlap)}
