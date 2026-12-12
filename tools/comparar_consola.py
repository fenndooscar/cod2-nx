#!/usr/bin/env python3
# cod2 - A/B two Nintendo Switch console runs frame by frame (compare_console).
"""Compare two cod2 console runs rigorously and reproducibly.

Usage
-----
  python tools/comparar_consola.py <folder_a> <folder_b>
  python tools/comparar_consola.py --autotest

Each folder is expected to look like one of the captures under switch-logs/:

  cod2_001.1.log      cod2 log, first part (the rotated-away file)
  cod2_001.log        cod2 log, continuation
  rex/rex_perfil.log  profiler reports (one per ~10 s), optional but expected

What is read
------------
- ``[nativo] C6 forma del fotograma <N>: <shape> (<p> passes, ...)`` is NOT a
  per-frame line: app/src/cod2_nativo_dibujos.cpp emits it only when the frame
  shape changes, when the counts cross the limits (more than 30 scene passes,
  4+ passes without depth, or depth cleared outside the pre-pass) and once
  every 20 s.  It is a *sample of frames with a timestamp and a scene
  fingerprint*, not a frame census.  The tool says so and reports coverage.
- ``[tiron] fotograma de <X> ms (...)`` is emitted only for frames slower than
  ``cod2_nativo_tiron_ms`` (60 ms default), so it is a slow-frame census, not
  a frame census.  It carries no frame index.
- ``[tiron] anillo: <N> dibujos, trabajando <T> ms`` carries the draw count of
  a slow frame, again without a frame index.  It is written by another thread
  ~19 ms after the C6 line of its frame, so the tool maps it to the last C6
  frame only when the lag is <= ``RING_MATCH_MAX_LAG_MS`` (8 ms), and prints
  the lag distribution so the reader sees why most of those lines cannot be
  attributed to a frame at all.
- ``==== <T> s | modo: ... | juego <F> fps | CPU total <C>%`` in
  ``rex/rex_perfil.log`` is a ~10 s report.  Its ``por fotograma:`` and
  ``gpu:`` blocks read 0 draws / 0.0 GPU ms in every report of this build
  (a known gap), so the tool counts them and does not use them.
- ``[nativo] ======== DIAGNOSTICO DE FPS`` (manual shortcut) carries
  ``fotograma <ms> ms (<fps> fps) sobre <n> fotogramas en <t> s``; the tool
  extracts those numbers because they are an independent in-game
  measurement, but they cover only the interval that was open when the
  shortcut was pressed.

How the frame series are built
------------------------------
The log files rotate.  They are merged by internal timestamp (the
``[YYYY-MM-DD HH:MM:SS.mmm]`` prefix), never by mtime; on a tie the file whose
first timestamp is earlier goes first.

A C6 record for frame N is written when frame N ends, i.e. at the boundary
with frame N+1.  Therefore ``t(N) - t(N-1)`` is the duration of frame N.  Two
series are produced:

- ``direct``: only pairs of consecutive C6 records whose frame indices are
  consecutive (duration of exactly one frame).  This is the measured series.
- ``interpolated``: every gap of ``dn`` frame indices is spread uniformly over
  those ``dn`` frames.  This fills the timeline but invents uniformity inside
  the gap, so it is reported separately and never used for the verdict.

Intervals larger than ``MAX_GAP_MS`` (5 s) are treated as a load, a menu stall
or a rotation boundary and are skipped (counted, not silently dropped).

What the comparison does
------------------------
1. Per run: frame range, wall duration, direct/interpolated series stats,
   shares over 33.3/50/60 ms, slow-frame lines, FPS diagnostic blocks.
2. Raw frame-index match over the overlap: paired median and mean ms, the
   sign of the difference, and a scene-fingerprint agreement (scene passes and
   exact shape per frame index).  If the agreement is low the tool states
   that the raw paired numbers are NOT a build comparison.
3. Content alignment: candidate frame-index offsets are collected from early
   shape-change events that are equal in both runs, then each candidate is
   scored by its longest run of identical scene fingerprints.  Those blocks
   are the only places where a paired comparison of ms is legitimate; the
   tool runs it there and reports the wall-clock offset of each block, which
   exposes the intro/menu dwell.
4. The ~10 s profiler series of both runs side by side, and a coarse lag
   correlation of that series (10 s windows only, never used for the verdict).

Self-check
----------
``--autotest`` writes a synthetic pair of tiny runs to a temporary directory
and asserts the parser, the rotation join, the 5 s gap rule, the fingerprint,
the offset search and the paired statistics.  It needs no console.

No third-party dependency.  Only the Python standard library.
"""

from __future__ import annotations

import argparse
import datetime
import math
import os
import random
import re
import statistics
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

EPOCH = datetime.datetime(2000, 1, 1)
MAX_GAP_MS = 5000.0
OVER_MS = (33.3, 50.0, 60.0)
FINGERPRINT_STRIDE = 5
ALIGN_RUN_MIN = 30          # shortest exact-fingerprint block we will pair on
ALIGN_MIN_PAIRS = 30        # below this a paired block is "too few to judge"
VERDICT_MIN_PAIRS = 100     # below this the tool refuses an overall verdict
CAP_MS = 17.5               # a 60 Hz display cap is ~16.7 ms; 17.5 is generous
RING_MATCH_MAX_LAG_MS = 8.0 # beyond this the ring->frame mapping is not credible
BOOTSTRAP_RESAMPLES = 300
RANDOM_SEED = 20240122

TS_RE = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+)\]")
C6_RE = re.compile(
    r"\[nativo\] C6 forma del fotograma (\d+): (\S+) "
    r"\((\d+) pases de escena, (\d+) escritores de Z, (\d+) borrados, "
    r"(\d+) de ellos fuera del pre-pase, (\d+) pases sin profundidad\)"
)
TIRON_RE = re.compile(
    r"\[tiron\] fotograma de ([\d.]+) ms"
    r"(?: \(GPU ([\d.]+) reales, grabar ([\d.]+)\))?"
)
ANILLO_RE = re.compile(r"\[tiron\] anillo: (\d+) dibujos, trabajando ([\d.]+) ms")
DIAG_RE = re.compile(
    r"fotograma ([\d.]+) ms \(([\d.]+) fps\) sobre (\d+) fotogramas en ([\d.]+) s"
    r"(?:; GPU ocupada ([\d.]+) ms por fotograma \(([\d.]+) % del tiempo\), "
    r"hueco entre trabajos ([\d.]+) ms)?"
)
PERFIL_RE = re.compile(
    r"==== ([\d.]+) s \| modo: ([^|]+)\| juego ([\d.]+) fps \| CPU total (\d+)%"
)
CLOCKS_RE = re.compile(
    r"relojes: CPU ([\d.]+) MHz, GPU ([\d.]+) MHz, memoria ([\d.]+) MHz"
    r".*SoC ([\d.]+) C, placa ([\d.]+) C"
)
PF_RE = re.compile(r"por fotograma: (\d+) dibujados")
GPU_RE = re.compile(r"gpu: ([\d.]+) ms por fotograma")
PRES_RE = re.compile(r"reparto de PaintAndPresent, (\d+) fotogramas .*TOTAL ([\d.]+)")
# `[presentador] adquisicion anticipada: 10199 de 10200 fotogramas sin esperar (100.0 %)`
PRESENTADAS_RE = re.compile(r"adquisicion anticipada: (\d+) de \d+ fotogramas")


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------


def parse_ts(text: str) -> float:
    """Seconds since EPOCH for a log timestamp.  Naive on purpose (no TZ)."""
    dt = datetime.datetime.strptime(text, "%Y-%m-%d %H:%M:%S.%f")
    return (dt - EPOCH).total_seconds()


def fmt_ts(seconds: float) -> str:
    return (EPOCH + datetime.timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def pct(values_sorted: list[float], q: float) -> float:
    """Linear-interpolated percentile of an already sorted list."""
    if not values_sorted:
        return float("nan")
    if len(values_sorted) == 1:
        return values_sorted[0]
    pos = q * (len(values_sorted) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return values_sorted[lo]
    return values_sorted[lo] + (values_sorted[hi] - values_sorted[lo]) * (pos - lo)


def wilson_interval(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Wilson score interval for k successes out of n (95 % by default)."""
    if n <= 0:
        return (float("nan"), float("nan"))
    p = k / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def mean_ci(values: list[float], z: float = 1.959963984540054) -> tuple[float, float]:
    """Normal-approximation 95 % CI of the mean (n >= 30 assumed by callers)."""
    n = len(values)
    if n < 2:
        return (float("nan"), float("nan"))
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / (n - 1)
    half = z * math.sqrt(var / n)
    return (mean - half, mean + half)


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class C6:
    ts: float
    frame: int
    shape: str
    passes: int
    zwriters: int
    clears: int
    nodepth: int

    def fingerprint(self) -> tuple[str, int, int, int, int]:
        return (self.shape, self.passes, self.zwriters, self.clears, self.nodepth)


@dataclass(frozen=True)
class Tiron:
    ts: float
    ms: float
    gpu_ms: float | None
    record_ms: float | None


@dataclass(frozen=True)
class Anillo:
    ts: float
    draws: int
    work_ms: float


@dataclass(frozen=True)
class Diag:
    ts: float
    frame_ms: float
    fps: float
    frames: int
    seconds: float
    gpu_ms: float | None
    gpu_pct: float | None
    gap_ms: float | None


@dataclass
class PerfilReport:
    dt_s: float
    mode: str
    fps: float
    cpu: int
    cpu_mhz: float | None = None
    gpu_mhz: float | None = None
    mem_mhz: float | None = None
    soc_c: float | None = None


@dataclass
class FileInfo:
    path: Path
    lines: int
    first_ts: float | None
    last_ts: float | None


@dataclass
class Run:
    label: str
    folder: Path
    files: list[FileInfo] = field(default_factory=list)
    c6: list[C6] = field(default_factory=list)
    tiron: list[Tiron] = field(default_factory=list)
    anillo: list[Anillo] = field(default_factory=list)
    diag: list[Diag] = field(default_factory=list)
    presenter: list[float] = field(default_factory=list)
    perfil: list[PerfilReport] = field(default_factory=list)
    perfil_clocks: list[str] = field(default_factory=list)
    perfil_pf_total: int = 0
    perfil_pf_zero: int = 0
    perfil_gpu_zero: int = 0
    # (timestamp, frames presented so far) from `[presentador] adquisicion anticipada: N de M fotogramas`.
    # This is the only exact per-frame denominator in a cod2 log: the C6 anchors are submissions, and the
    # profiler's `juego N fps` column is a 10 s average. The counter is emitted every 600 presents.
    presented_marks: list[tuple[datetime, int]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def presented(self) -> int:
        """Presented frames between the first and the last mark, or 0 when the log has no mark."""
        if len(self.presented_marks) < 2:
            return 0
        return self.presented_marks[-1][1] - self.presented_marks[0][1]


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def scan_file(path: Path) -> FileInfo:
    lines = 0
    first = None
    last = None
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            lines += 1
            m = TS_RE.match(line)
            if m:
                t = parse_ts(m.group(1))
                if first is None:
                    first = t
                last = t
    return FileInfo(path=path, lines=lines, first_ts=first, last_ts=last)


def load_cod2_files(folder: Path) -> list[FileInfo]:
    paths = sorted(folder.glob("cod2_*.log"))
    if not paths:
        raise SystemExit(f"no cod2_*.log under {folder}")
    infos = [scan_file(p) for p in paths]
    # Internal chronology: the file whose first timestamp is earlier comes
    # first.  File mtime is deliberately ignored (a copy or a sync reorders it).
    infos.sort(
        key=lambda fi: (
            fi.first_ts is None,
            fi.first_ts if fi.first_ts is not None else 0.0,
            fi.path.name,
        )
    )
    return infos


def load_run(folder: Path, label: str) -> Run:
    folder = Path(folder)
    if not folder.is_dir():
        raise SystemExit(f"not a folder: {folder}")
    run = Run(label=label, folder=folder)
    run.files = load_cod2_files(folder)

    raw_c6: list[tuple[float, int, int, C6]] = []
    raw_tiron: list[tuple[float, int, int, Tiron]] = []
    raw_anillo: list[tuple[float, int, int, Anillo]] = []
    raw_diag: list[tuple[float, int, int, Diag]] = []
    # `[presentador] adquisicion anticipada: N de M fotogramas`: the exact presented-frame counter, emitted
    # every 600 presents. It is the denominator the slow-frame census belongs to.
    raw_presented: list[tuple[float, int, int, int]] = []

    for rank, info in enumerate(run.files):
        with open(info.path, "r", encoding="utf-8", errors="replace") as fh:
            for line_no, line in enumerate(fh, 1):
                m = TS_RE.match(line)
                if not m:
                    continue
                ts = parse_ts(m.group(1))

                m = C6_RE.search(line)
                if m:
                    raw_c6.append(
                        (
                            ts,
                            rank,
                            line_no,
                            C6(
                                ts=ts,
                                frame=int(m.group(1)),
                                shape=m.group(2),
                                passes=int(m.group(3)),
                                zwriters=int(m.group(4)),
                                clears=int(m.group(5)),
                                nodepth=int(m.group(7)),
                            ),
                        )
                    )
                    continue

                m = PRESENTADAS_RE.search(line)
                if m:
                    raw_presented.append((ts, rank, line_no, int(m.group(1))))
                    continue

                m = TIRON_RE.search(line)
                if m:
                    raw_tiron.append(
                        (
                            ts,
                            rank,
                            line_no,
                            Tiron(
                                ts=ts,
                                ms=float(m.group(1)),
                                gpu_ms=float(m.group(2)) if m.group(2) else None,
                                record_ms=float(m.group(3)) if m.group(3) else None,
                            ),
                        )
                    )
                    continue

                m = ANILLO_RE.search(line)
                if m:
                    raw_anillo.append(
                        (
                            ts,
                            rank,
                            line_no,
                            Anillo(ts=ts, draws=int(m.group(1)), work_ms=float(m.group(2))),
                        )
                    )
                    continue

                m = DIAG_RE.search(line)
                if m:
                    raw_diag.append(
                        (
                            ts,
                            rank,
                            line_no,
                            Diag(
                                ts=ts,
                                frame_ms=float(m.group(1)),
                                fps=float(m.group(2)),
                                frames=int(m.group(3)),
                                seconds=float(m.group(4)),
                                gpu_ms=float(m.group(5)) if m.group(5) else None,
                                gpu_pct=float(m.group(6)) if m.group(6) else None,
                                gap_ms=float(m.group(7)) if m.group(7) else None,
                            ),
                        )
                    )

    # Internal chronology, then a defensive exact-duplicate removal (a log
    # rotation can repeat the line that straddles the boundary).
    raw_c6.sort(key=lambda r: (r[0], r[1], r[2]))
    raw_tiron.sort(key=lambda r: (r[0], r[1], r[2]))
    raw_anillo.sort(key=lambda r: (r[0], r[1], r[2]))
    raw_diag.sort(key=lambda r: (r[0], r[1], r[2]))
    raw_presented.sort(key=lambda r: (r[0], r[1], r[2]))

    seen_presented: set[int] = set()
    for ts, _, _, frames in raw_presented:
        if frames in seen_presented:
            continue
        seen_presented.add(frames)
        run.presented_marks.append((ts, frames))

    seen: set[tuple] = set()
    for _, _, _, item in raw_c6:
        key = (round(item.ts, 3), item.frame)
        if key in seen:
            continue
        seen.add(key)
        run.c6.append(item)
    seen.clear()
    for _, _, _, item in raw_tiron:
        key = (round(item.ts, 3), round(item.ms, 3))
        if key in seen:
            continue
        seen.add(key)
        run.tiron.append(item)
    seen.clear()
    for _, _, _, item in raw_anillo:
        key = (round(item.ts, 3), item.draws, round(item.work_ms, 3))
        if key in seen:
            continue
        seen.add(key)
        run.anillo.append(item)
    seen.clear()
    for _, _, _, item in raw_diag:
        key = (round(item.ts, 3), round(item.frame_ms, 3))
        if key in seen:
            continue
        seen.add(key)
        run.diag.append(item)

    if not run.c6:
        raise SystemExit(f"no C6 shape lines under {folder}")

    frames = [e.frame for e in run.c6]
    if any(b <= a for a, b in zip(frames, frames[1:])):
        run.warnings.append(
            "C6 frame indices are not strictly increasing after the timestamp merge; "
            "the series below assumes they are"
        )

    # Presenter reports are plain log lines; count them and keep the TOTAL.
    for info in run.files:
        with open(info.path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                m = PRES_RE.search(line)
                if m:
                    run.presenter.append(float(m.group(2)))

    load_perfil(run)
    return run


def load_perfil(run: Run) -> None:
    path = run.folder / "rex" / "rex_perfil.log"
    if not path.is_file():
        run.warnings.append(f"missing profiler log: {path}")
        return
    current = None
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            m = PERFIL_RE.search(line)
            if m:
                current = PerfilReport(
                    dt_s=float(m.group(1)),
                    mode=m.group(2).strip(),
                    fps=float(m.group(3)),
                    cpu=int(m.group(4)),
                )
                run.perfil.append(current)
                continue
            m = CLOCKS_RE.search(line)
            if m:
                stripped = line.strip()
                if stripped not in run.perfil_clocks:
                    run.perfil_clocks.append(stripped)
                if current is not None:
                    current.cpu_mhz = float(m.group(1))
                    current.gpu_mhz = float(m.group(2))
                    current.mem_mhz = float(m.group(3))
                    current.soc_c = float(m.group(4))
                continue
            m = PF_RE.search(line)
            if m:
                run.perfil_pf_total += 1
                if int(m.group(1)) == 0:
                    run.perfil_pf_zero += 1
                continue
            m = GPU_RE.search(line)
            if m and float(m.group(1)) == 0.0:
                run.perfil_gpu_zero += 1


# ---------------------------------------------------------------------------
# Series and statistics
# ---------------------------------------------------------------------------


def build_series(c6: list[C6]) -> tuple[dict[int, float], dict[int, float], dict[str, int]]:
    """Return (direct, interpolated, counters).

    direct[N] is the measured duration of frame N (C6 records at N-1 and N
    with consecutive frame indices and an interval <= MAX_GAP_MS).
    interpolated[N] spreads each gap uniformly over the skipped frames.
    """
    direct: dict[int, float] = {}
    interp: dict[int, float] = {}
    counters = {
        "non_consecutive_gaps": 0,
        "long_gaps_skipped": 0,
        "bad_intervals": 0,
        "spread_frames": 0,
    }
    for a, b in zip(c6, c6[1:]):
        dt_ms = (b.ts - a.ts) * 1000.0
        dn = b.frame - a.frame
        if dn <= 0 or dt_ms <= 0.0:
            counters["bad_intervals"] += 1
            continue
        if dt_ms > MAX_GAP_MS:
            counters["long_gaps_skipped"] += 1
            continue
        if dn == 1:
            direct[b.frame] = dt_ms
            interp[b.frame] = dt_ms
        else:
            counters["non_consecutive_gaps"] += 1
            counters["spread_frames"] += dn
            for k in range(1, dn + 1):
                interp[a.frame + k] = dt_ms / dn
    return direct, interp, counters


def summarize_ms(series: dict[int, float]) -> dict[str, float]:
    values = sorted(series.values())
    n = len(values)
    if n == 0:
        return {"n": 0}
    fps = sorted(1000.0 / v for v in values if v > 0.0)
    out = {
        "n": float(n),
        "ms_mean": statistics.mean(values),
        "ms_median": pct(values, 0.5),
        "ms_p5": pct(values, 0.05),
        "ms_p95": pct(values, 0.95),
        "fps_mean": statistics.mean(fps),
        "fps_median": pct(fps, 0.5),
        "fps_p5": pct(fps, 0.05),
    }
    for threshold in OVER_MS:
        out[f"over_{threshold}"] = 100.0 * sum(1 for v in values if v > threshold) / n
    return out


def build_frame_states(c6: list[C6]) -> dict[int, C6]:
    """Map every frame index in the covered range to its last C6 fingerprint."""
    states: dict[int, C6] = {}
    current = None
    idx = 0
    lo = c6[0].frame
    hi = c6[-1].frame
    for frame in range(lo, hi + 1):
        while idx < len(c6) and c6[idx].frame <= frame:
            current = c6[idx]
            idx += 1
        states[frame] = current
    return states


def rle_events(c6: list[C6]) -> list[C6]:
    """Keep the first C6 record of every run of equal scene fingerprint."""
    events: list[C6] = []
    previous = None
    for record in c6:
        key = record.fingerprint()
        if key != previous:
            events.append(record)
        previous = key
    return events


def pearson(x: list[float], y: list[float]) -> float:
    n = len(x)
    if n < 2:
        return float("nan")
    mx = sum(x) / n
    my = sum(y) / n
    sxx = sum((v - mx) ** 2 for v in x)
    syy = sum((v - my) ** 2 for v in y)
    if sxx <= 0.0 or syy <= 0.0:
        return float("nan")
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    return sxy / math.sqrt(sxx * syy)


@dataclass
class PairedResult:
    n: int
    median_a: float
    median_b: float
    median_diff: float
    ratio: float
    mean_a: float
    mean_b: float
    mean_diff: float
    mean_ci_lo: float
    mean_ci_hi: float
    faster_a: int
    faster_b: int
    ties: int
    sign_p: float
    sign_lo: float
    sign_hi: float


def paired_stats(pairs: list[tuple[float, float]]) -> PairedResult:
    n = len(pairs)
    a = [p[0] for p in pairs]
    b = [p[1] for p in pairs]
    diffs = [p[0] - p[1] for p in pairs]
    median_a = statistics.median(a)
    median_b = statistics.median(b)
    mean_diff = sum(diffs) / n
    ci_lo, ci_hi = mean_ci(diffs) if n >= 2 else (float("nan"), float("nan"))
    faster_a = sum(1 for d in diffs if d < 0.0)
    faster_b = sum(1 for d in diffs if d > 0.0)
    ties = n - faster_a - faster_b
    non_tie = faster_a + faster_b
    if non_tie > 0:
        p = faster_a / non_tie
        lo, hi = wilson_interval(faster_a, non_tie)
    else:
        p = lo = hi = float("nan")
    ratio = median_a / median_b if median_b else float("inf")
    return PairedResult(
        n=n,
        median_a=median_a,
        median_b=median_b,
        median_diff=median_a - median_b,
        ratio=ratio,
        mean_a=sum(a) / n,
        mean_b=sum(b) / n,
        mean_diff=mean_diff,
        mean_ci_lo=ci_lo,
        mean_ci_hi=ci_hi,
        faster_a=faster_a,
        faster_b=faster_b,
        ties=ties,
        sign_p=p,
        sign_lo=lo,
        sign_hi=hi,
    )


def paired_sign_verdict(result: PairedResult) -> str:
    """Which side is faster from the paired mean difference CI."""
    if math.isnan(result.mean_ci_lo) or math.isnan(result.mean_ci_hi):
        return "undetermined"
    if result.mean_ci_hi < 0.0:
        return "A faster"
    if result.mean_ci_lo > 0.0:
        return "B faster"
    return "indistinguishable"


# ---------------------------------------------------------------------------
# Alignment
# ---------------------------------------------------------------------------


@dataclass
class AlignedBlock:
    offset: int
    votes: int
    start_a: int
    end_a: int
    length: int
    wall_offset_s: float
    pairs: list[tuple[float, float]] = field(default_factory=list)
    paired: PairedResult | None = None


def exact_run(
    states_a: dict[int, C6], states_b: dict[int, C6], offset: int
) -> tuple[int, int, int]:
    """Longest contiguous run of identical fingerprints at B[n+offset]."""
    lo = max(min(states_a), min(states_b) - offset)
    hi = min(max(states_a), max(states_b) - offset)
    best_len = 0
    best_start = lo
    best_end = lo
    current_len = 0
    current_start = lo
    for frame in range(lo, hi + 1):
        if states_a[frame].fingerprint() == states_b[frame + offset].fingerprint():
            if current_len == 0:
                current_start = frame
            current_len += 1
            if current_len > best_len:
                best_len = current_len
                best_start = current_start
                best_end = frame
        else:
            current_len = 0
    return best_len, best_start, best_end


def candidate_offsets(
    events_a: list[C6], events_b: list[C6], first_events: int = 80,
    cluster_frames: int = 20, max_clusters: int = 24
) -> list[tuple[int, int]]:
    """Offsets voted by early shape-change events that are equal in both runs."""
    votes: dict[int, int] = {}
    for a in events_a[:first_events]:
        for b in events_b[:first_events]:
            if a.shape == b.shape and a.passes == b.passes:
                offset = b.frame - a.frame
                votes[offset] = votes.get(offset, 0) + 1
    clusters: list[int] = []
    for offset in sorted(votes, key=lambda d: (-votes[d], d)):
        if all(abs(offset - kept) > cluster_frames for kept in clusters):
            clusters.append(offset)
        if len(clusters) >= max_clusters:
            break
    return [(offset, votes[offset]) for offset in clusters]


def attach_ring_draws(run: Run) -> tuple[dict[int, int], list[float]]:
    """Map each [tiron] anillo draw count to the C6 frame it belongs to.

    The ring line has no frame index and is written by a different thread, so
    the only mapping available is "the last C6 frame recorded at or before the
    ring line".  That is approximate: the caller gets the draw counts AND the
    distribution of that lag in milliseconds, so it can judge the mapping
    instead of trusting it.
    """
    draws: dict[int, int] = {}
    lags: list[float] = []
    if not run.c6 or not run.anillo:
        return draws, lags
    index = 0
    for ring in run.anillo:
        while index + 1 < len(run.c6) and run.c6[index + 1].ts <= ring.ts:
            index += 1
        # Only keep the mapping when the C6 line is close enough that "the last
        # one before the ring line" is plausibly the same frame; a lag of one
        # whole frame or more means the assignment is a coin toss.
        lag_ms = (ring.ts - run.c6[index].ts) * 1000.0
        lags.append(lag_ms)
        if lag_ms <= RING_MATCH_MAX_LAG_MS:
            draws[run.c6[index].frame] = ring.draws
    return draws, lags


def sampled_match(
    states_a: dict[int, C6], states_b: dict[int, C6], offset: int,
    stride: int = FINGERPRINT_STRIDE, exact: bool = False
) -> tuple[float, int]:
    lo = max(min(states_a), min(states_b) - offset)
    hi = min(max(states_a), max(states_b) - offset)
    if hi < lo:
        return (float("nan"), 0)
    equal = 0
    total = 0
    for frame in range(lo, hi + 1, stride):
        a = states_a[frame]
        b = states_b[frame + offset]
        if (a.fingerprint() == b.fingerprint()) if exact else (a.passes == b.passes):
            equal += 1
        total += 1
    return (equal / total if total else float("nan"), total)


def aligned_blocks(
    run_a: Run, run_b: Run, states_a: dict[int, C6], states_b: dict[int, C6],
    direct_a: dict[int, float], direct_b: dict[int, float],
) -> list[AlignedBlock]:
    events_a = rle_events(run_a.c6)
    events_b = rle_events(run_b.c6)
    blocks: list[AlignedBlock] = []
    for offset, votes in candidate_offsets(events_a, events_b):
        length, start, end = exact_run(states_a, states_b, offset)
        if length < ALIGN_RUN_MIN:
            continue
        wall_offsets = sorted(
            states_b[frame + offset].ts - states_a[frame].ts
            for frame in range(start, end + 1)
        )
        wall = pct(wall_offsets, 0.5)
        block = AlignedBlock(
            offset=offset,
            votes=votes,
            start_a=start,
            end_a=end,
            length=length,
            wall_offset_s=wall,
        )
        block.pairs = [
            (direct_a[frame], direct_b[frame + offset])
            for frame in range(start, end + 1)
            if frame in direct_a and frame + offset in direct_b
        ]
        blocks.append(block)
    # Keep the longest exact runs; a loop/menu can be matched at several
    # equivalent offsets, and the wall offset column exposes that.
    blocks.sort(key=lambda b: (-b.length, -b.votes, b.offset))
    return blocks


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def print_run(run: Run) -> None:
    direct, interp, counters = build_series(run.c6)
    frames = [e.frame for e in run.c6]
    span_s = (run.c6[-1].ts - run.c6[0].ts)
    slots = frames[-1] - frames[0]
    print(f"=== RUN {run.label}: {run.folder} ===")
    print("files, in internal chronology (mtime ignored):")
    for info in run.files:
        first = fmt_ts(info.first_ts) if info.first_ts is not None else "?"
        last = fmt_ts(info.last_ts) if info.last_ts is not None else "?"
        print(f"  {info.path.name:16s} {info.lines:6d} lines  {first} .. {last}")
    print(
        f"C6 shape lines: {len(run.c6)}  frames {frames[0]}..{frames[-1]}  "
        f"wall {span_s:.3f} s"
    )
    print(
        "  note: the C6 line is written on a shape change, on the count limits "
        "and every 20 s, not on every frame."
    )
    if span_s > 0:
        # Whole-session frames per wall second.  It includes the boot, the menus
        # and every load stall, and the two runs stop at different points, so it
        # is NOT the frame rate of the scene and is never compared across runs.
        whole = (frames[-1] - frames[0]) / span_s
        print(
            f"  whole-session frames/wall second: {whole:.3f} fps "
            f"({frames[-1] - frames[0]} frames over {span_s:.3f} s). This includes "
            f"boot, menus and loads; it is not the frame rate of the scene."
        )

    if direct:
        s = summarize_ms(direct)
        coverage = 100.0 * len(direct) / slots if slots else float("nan")
        print(
            f"direct per-frame samples (consecutive C6 frames): {len(direct)} / "
            f"{slots} frame slots ({coverage:.1f}%)"
        )
        print(
            f"  fps mean/median/p5   {s['fps_mean']:8.2f} / {s['fps_median']:8.2f} / "
            f"{s['fps_p5']:8.2f}"
        )
        print(
            f"  ms  mean/median/p95  {s['ms_mean']:8.2f} / {s['ms_median']:8.2f} / "
            f"{s['ms_p95']:8.2f}"
        )
        shares = " / ".join(
            f"{threshold:g} ms {s[f'over_{threshold}']:6.2f}%" for threshold in OVER_MS
        )
        print(f"  share over           {shares}")
    else:
        print("direct per-frame samples: none (no consecutive C6 frames)")

    if interp:
        s = summarize_ms(interp)
        print(
            f"interpolated series (gaps spread over skipped frames): {len(interp)} samples"
        )
        print(
            f"  ms  mean/median/p95  {s['ms_mean']:8.2f} / {s['ms_median']:8.2f} / "
            f"{s['ms_p95']:8.2f}"
        )
        shares = " / ".join(
            f"{threshold:g} ms {s[f'over_{threshold}']:6.2f}%" for threshold in OVER_MS
        )
        print(f"  share over           {shares}")
    print(
        f"  gaps: {counters['non_consecutive_gaps']} multi-frame gaps spread over "
        f"{counters['spread_frames']} frames; {counters['long_gaps_skipped']} "
        f"intervals > {MAX_GAP_MS / 1000.0:g} s skipped; "
        f"{counters['bad_intervals']} skipped as non-monotonic"
    )
    if span_s > 0:
        direct_sum = sum(direct.values()) / 1000.0 if direct else 0.0
        interp_sum = sum(interp.values()) / 1000.0 if interp else 0.0
        print(
            f"  wall time accounted for: direct {100.0 * direct_sum / span_s:.1f}%, "
            f"interpolated {100.0 * interp_sum / span_s:.1f}% of {span_s:.3f} s. "
            f"What is missing is the cut gaps and the load/menu stalls: no series "
            f"here covers the whole session, which is why the whole-session "
            f"frames/wall second above cannot be inverted into a frame time."
        )

    if run.tiron:
        values = sorted(t.ms for t in run.tiron)
        # The census is per PRESENTED frame, not per C6 sample: the line is emitted from Presentar()
        # (app/src/cod2_nativo_destinos.cpp, the block that formats "[tiron] fotograma de"). Dividing it by
        # the C6 anchors, which are submissions, overstates the denominator by the submissions-per-frame
        # factor and reads as a fraction of a percent when the truth is tens of percent.
        share = 100.0 * len(values) / run.presented if run.presented else None
        if share is not None:
            print(
                f"slow-frame lines ([tiron] fotograma): {len(values)} of {run.presented} presented frames "
                f"= {share:.1f} %"
            )
        else:
            per_1000 = 1000.0 * len(values) / slots if slots else float("nan")
            print(
                f"slow-frame lines ([tiron] fotograma): {len(values)} = {per_1000:.1f} per "
                f"1000 frame slots (no presented-frame counter in this folder)"
            )
        print(
            f"  ms min/median/mean/p90/max  {values[0]:.1f} / {pct(values, 0.5):.1f} / "
            f"{statistics.mean(values):.2f} / {pct(values, 0.9):.1f} / {values[-1]:.1f}"
        )
        print(
            "  note: only frames over cod2_nativo_tiron_ms are written, and the line carries no frame index, "
            "so this is a censored census and not a frame-to-frame series."
        )
    else:
        print("slow-frame lines ([tiron] fotograma): 0")

    print(f"FPS diagnostic blocks: {len(run.diag)}")
    for diag in run.diag:
        extra = ""
        if diag.gpu_ms is not None:
            extra = (
                f"; GPU busy {diag.gpu_ms:.2f} ms/frame ({diag.gpu_pct:.0f}%), "
                f"gap {diag.gap_ms:.2f} ms"
            )
        print(
            f"  fotograma {diag.frame_ms:.1f} ms ({diag.fps:.1f} fps) over "
            f"{diag.frames} frames in {diag.seconds:.1f} s{extra}"
        )

    if run.presenter:
        values = sorted(run.presenter)
        print(
            f"presenter reports: {len(values)}; TOTAL mean/median "
            f"{statistics.mean(values):.2f} / {pct(values, 0.5):.2f} ms"
        )
    else:
        print("presenter reports: 0")

    if run.perfil:
        print(f"rex_perfil reports: {len(run.perfil)}")
        if run.perfil_pf_total:
            print(
                f"  per-frame block: {run.perfil_pf_total} reports, "
                f"{run.perfil_pf_zero} with 0 draws and {run.perfil_gpu_zero} with "
                f"0.0 GPU ms (the known gap in this build)"
            )
        if run.perfil_clocks:
            clock_sets = {
                (r.cpu_mhz, r.gpu_mhz, r.mem_mhz) for r in run.perfil if r.cpu_mhz
            }
            socs = [r.soc_c for r in run.perfil if r.soc_c is not None]
            if len(clock_sets) == 1:
                cpu, gpu, mem = next(iter(clock_sets))
                soc_text = (
                    f"; SoC {min(socs):.1f}..{max(socs):.1f} C" if socs else ""
                )
                print(
                    f"  clocks constant: CPU {cpu:.1f} MHz, GPU {gpu:.1f} MHz, "
                    f"memory {mem:.1f} MHz{soc_text}"
                )
            else:
                print(f"  clocks: {len(clock_sets)} different clock sets (confounder):")
                for cpu, gpu, mem in sorted(clock_sets):
                    print(f"    CPU {cpu:.1f}, GPU {gpu:.1f}, memory {mem:.1f} MHz")
    else:
        print("rex_perfil reports: 0 (missing profiler log)")

    for warning in run.warnings:
        print(f"  WARNING: {warning}")
    print()


def print_raw_match(
    run_a: Run, run_b: Run, states_a: dict[int, C6], states_b: dict[int, C6],
    direct_a: dict[int, float], direct_b: dict[int, float],
    interp_a: dict[int, float], interp_b: dict[int, float],
) -> None:
    common = sorted(set(states_a) & set(states_b))
    if not common:
        print("=== RAW FRAME-INDEX MATCH ===\nno common frame indices\n")
        return

    pass_equal = sum(1 for n in common if states_a[n].passes == states_b[n].passes)
    shape_equal = sum(1 for n in common if states_a[n].shape == states_b[n].shape)
    tuple_equal = sum(
        1 for n in common if states_a[n].fingerprint() == states_b[n].fingerprint()
    )
    passes_a = [float(states_a[n].passes) for n in common]
    passes_b = [float(states_b[n].passes) for n in common]
    r = pearson(passes_a, passes_b)
    print("=== RAW FRAME-INDEX MATCH (over the whole overlap) ===")
    print(f"common frame indices: {len(common)}")
    print(
        f"fingerprint: passes equal {100.0 * pass_equal / len(common):.2f}%, "
        f"shape equal {100.0 * shape_equal / len(common):.2f}%, "
        f"whole tuple equal {100.0 * tuple_equal / len(common):.2f}%, "
        f"Pearson r(passes) = {r:.3f}"
    )
    print(
        "  the fingerprint is the C6 shape (P/c/Z/C/x per scene pass) and its counts; "
        "agreement is the only evidence that two frame indices show the same content."
    )

    for label, series_a, series_b in (
        ("direct (measured)", direct_a, direct_b),
        ("interpolated", interp_a, interp_b),
    ):
        common_samples = sorted(set(series_a) & set(series_b))
        if not common_samples:
            print(f"{label} paired samples: none")
            continue
        pairs = [(series_a[n], series_b[n]) for n in common_samples]
        result = paired_stats(pairs)
        print(f"{label} paired samples on identical indices: {result.n}")
        print(
            f"  median ms A/B {result.median_a:8.2f} / {result.median_b:8.2f}  "
            f"difference {result.median_diff:+8.2f}  ratio {result.ratio:.3f}"
        )
        print(
            f"  mean   ms A/B {result.mean_a:8.2f} / {result.mean_b:8.2f}  "
            f"difference {result.mean_diff:+8.2f} ms, 95% CI "
            f"[{result.mean_ci_lo:+.2f}, {result.mean_ci_hi:+.2f}]"
        )
        print(
            f"  faster: A {result.faster_a}, B {result.faster_b}, ties {result.ties}; "
            f"P(A faster | non-tie) = {result.sign_p:.3f} "
            f"[{result.sign_lo:.3f}, {result.sign_hi:.3f}]"
        )

    aligned = 100.0 * tuple_equal / len(common)
    print(
        f"VERDICT: raw frame-index alignment is "
        f"{'USABLE' if aligned >= 80.0 else 'NOT usable'} "
        f"(whole-tuple agreement {aligned:.2f}%)."
    )
    if aligned < 80.0:
        print(
            "  The indices do not show the same content, so the raw paired medians above "
            "are not a build comparison; use the aligned blocks below."
        )
    print()


def print_alignment(
    run_a: Run, run_b: Run, states_a: dict[int, C6], states_b: dict[int, C6],
    blocks: list[AlignedBlock],
) -> list[AlignedBlock]:
    print("=== CONTENT ALIGNMENT (scene fingerprint) ===")
    if not blocks:
        print("no run of identical scene fingerprints at any candidate offset\n")
        return []
    draws_a, lags_a = attach_ring_draws(run_a)
    draws_b, lags_b = attach_ring_draws(run_b)
    if lags_a and lags_b:
        kept_a = sum(1 for v in lags_a if v <= RING_MATCH_MAX_LAG_MS)
        kept_b = sum(1 for v in lags_b if v <= RING_MATCH_MAX_LAG_MS)
        print(
            f"ring-line to C6 mapping lag: A median {pct(sorted(lags_a), 0.5):.1f} ms "
            f"(p90 {pct(sorted(lags_a), 0.9):.1f}), B median "
            f"{pct(sorted(lags_b), 0.5):.1f} ms (p90 {pct(sorted(lags_b), 0.9):.1f}); "
            f"within the {RING_MATCH_MAX_LAG_MS:g} ms gate: {kept_a} of "
            f"{len(lags_a)} A lines and {kept_b} of {len(lags_b)} B lines."
        )
    print("blocks of identical whole fingerprint (A frame n <-> B frame n+offset):")
    for block in blocks:
        print(
            f"  offset {block.offset:+6d}  votes {block.votes:3d}  "
            f"A {block.start_a}..{block.end_a} ({block.length} frames)  "
            f"wall offset {block.wall_offset_s:9.3f} s"
        )
        ring_pairs = [
            (draws_a[frame], draws_b[frame + block.offset])
            for frame in range(block.start_a, block.end_a + 1)
            if frame in draws_a and frame + block.offset in draws_b
        ]
        if ring_pairs:
            ratio = pearson(
                [float(a) for a, _ in ring_pairs], [float(b) for _, b in ring_pairs]
            )
            equal = sum(1 for a, b in ring_pairs if a == b)
            print(
                f"    ring draw counts on {len(ring_pairs)} matched frames with a ring "
                f"line (approximate mapping): equal {100.0 * equal / len(ring_pairs):.0f}%, "
                f"Pearson r = {ratio:.3f}"
            )
        if block.pairs:
            result = paired_stats(block.pairs)
            block.paired = result
            verdict = paired_sign_verdict(result)
            print(
                f"    paired direct samples: {result.n}  median ms A/B "
                f"{result.median_a:.2f} / {result.median_b:.2f}  "
                f"difference {result.median_diff:+.2f}  ratio {result.ratio:.3f}"
            )
            print(
                f"    mean difference {result.mean_diff:+.2f} ms, 95% CI "
                f"[{result.mean_ci_lo:+.2f}, {result.mean_ci_hi:+.2f}]; "
                f"A faster {result.faster_a}, B faster {result.faster_b}, ties "
                f"{result.ties} -> {verdict}"
            )
            if result.n < ALIGN_MIN_PAIRS:
                print(
                    f"    NOTE: only {result.n} pairs; below {ALIGN_MIN_PAIRS}, "
                    f"too few to judge."
                )
            if (
                result.median_a <= CAP_MS
                and result.median_b <= CAP_MS
            ):
                print(
                    "    NOTE: this block runs at the 60 Hz display cap, so it cannot "
                    "discriminate CPU cost."
                )
        else:
            print("    paired direct samples: 0")
    print(
        "  interpretation: several offsets inside a self-similar stretch (menu loop) "
        "can match; the wall offset column shows whether they describe the same moment."
    )
    print()

    # Where the scene structure agrees but the exact draw counts do not.
    print("route timeline, best candidate offset per 1000 A frames (pass counts):")
    offsets = [b.offset for b in blocks]
    lo_a, hi_a = min(states_a), max(states_a)
    lo_b, hi_b = min(states_b), max(states_b)
    for window_start in range(lo_a, hi_a + 1, 1000):
        window_end = min(window_start + 1000, hi_a + 1)
        best = (float("-inf"), 0, 0)
        for offset in offsets:
            lo = max(window_start, lo_b - offset)
            hi = min(window_end, hi_b - offset)
            if hi - lo < 300:
                continue
            equal = sum(
                1
                for n in range(lo, hi, 3)
                if states_a[n].passes == states_b[n + offset].passes
            )
            total = (hi - lo + 2) // 3
            score = equal / total
            if score > best[0]:
                best = (score, offset, total)
        if best[0] == float("-inf"):
            print(f"  A {window_start:5d}..{window_end - 1:5d}  no candidate fits")
        else:
            print(
                f"  A {window_start:5d}..{window_end - 1:5d}  offset {best[1]:+6d}  "
                f"pass-count match {best[0]:.2f} (n={best[2]})"
            )
    print()
    return blocks


def class_rows(
    states_a: dict[int, C6], states_b: dict[int, C6],
    direct_a: dict[int, float], direct_b: dict[int, float], groups: int,
) -> tuple[list[dict], int, int]:
    """One row per C6 shape present with >= groups direct samples in both runs."""
    buckets_a: dict[str, list[float]] = {}
    buckets_b: dict[str, list[float]] = {}
    for frame, ms in direct_a.items():
        buckets_a.setdefault(states_a[frame].shape, []).append(ms)
    for frame, ms in direct_b.items():
        buckets_b.setdefault(states_b[frame].shape, []).append(ms)
    rows: list[dict] = []
    for shape in sorted(buckets_a):
        if shape not in buckets_b:
            continue
        values_a = buckets_a[shape]
        values_b = buckets_b[shape]
        if len(values_a) < groups or len(values_b) < groups:
            continue
        median_a = statistics.median(values_a)
        median_b = statistics.median(values_b)
        rows.append(
            {
                "shape": shape,
                "n_a": len(values_a),
                "n_b": len(values_b),
                "median_a": median_a,
                "median_b": median_b,
                "diff": median_a - median_b,
                "weight": min(len(values_a), len(values_b)),
                "capped": median_a <= CAP_MS and median_b <= CAP_MS,
            }
        )
    return rows, len(buckets_a), len(buckets_b)


def weighted_median_difference(subset: list[dict]) -> float:
    total = sum(r["weight"] for r in subset)
    if not total:
        return float("nan")
    return sum(r["weight"] * r["diff"] for r in subset) / total


def bootstrap_classes(
    subset: list[dict], resamples: int = 2000
) -> tuple[float, float]:
    rng = random.Random(RANDOM_SEED)
    estimates = []
    for _ in range(resamples):
        draw = [subset[rng.randrange(len(subset))] for _ in subset]
        total = sum(r["weight"] for r in draw)
        if total:
            estimates.append(
                sum(r["weight"] * r["diff"] for r in draw) / total
            )
    if not estimates:
        return (float("nan"), float("nan"))
    estimates.sort()
    return (pct(estimates, 0.025), pct(estimates, 0.975))


def class_verdict(mean: float, lo: float, hi: float) -> str:
    if math.isnan(mean) or math.isnan(lo) or math.isnan(hi):
        return "undetermined"
    if hi < 0.0:
        return "A faster"
    if lo > 0.0:
        return "B faster"
    return "indistinguishable"


def sign_permutation_p(
    subset: list[dict], observed: float, resamples: int = 4000
) -> float:
    """One-sided p by flipping the sign of each class difference at random.

    The classes are the independent units here, not the frames: two frames of
    the same shape are not two independent samples of a build's speed.  This
    tests "are the class differences mostly negative?" without assuming any
    distribution of the per-class difference.
    """
    if len(subset) < 3 or math.isnan(observed):
        return float("nan")
    rng = random.Random(RANDOM_SEED + 1)
    at_or_below = 0
    for _ in range(resamples):
        flipped = []
        for row in subset:
            sign = 1.0 if rng.random() < 0.5 else -1.0
            flipped.append({**row, "diff": sign * row["diff"]})
        if weighted_median_difference(flipped) <= observed:
            at_or_below += 1
    return (at_or_below + 1) / (resamples + 1)


def print_class_rows(rows: list[dict], limit: int = 14) -> None:
    print(
        "  shape | n_A n_B | median ms A | median ms B | difference | capped"
    )
    for row in sorted(rows, key=lambda r: -r["weight"])[:limit]:
        print(
            f"  {row['shape'][:40]:40s} {row['n_a']:5d} {row['n_b']:5d} "
            f"{row['median_a']:9.1f} {row['median_b']:9.1f} "
            f"{row['diff']:+9.1f} {'yes' if row['capped'] else 'no'}"
        )
    if len(rows) > limit:
        print(f"  ... {len(rows) - limit} more classes, all in the weighted result")


def print_class_summary(title: str, rows: list[dict]) -> dict:
    """Print the weighted/uncapped result of one class set; return its numbers."""
    uncapped = [r for r in rows if not r["capped"]]
    out = {
        "rows": rows,
        "verdict": None,
        "mean": float("nan"),
        "lo": float("nan"),
        "hi": float("nan"),
        "covered": 0,
        "uncapped": len(uncapped),
    }
    for label, subset in (("all shapes", rows), ("uncapped shapes", uncapped)):
        if not subset:
            print(f"  {title} / {label}: empty")
            continue
        mean = weighted_median_difference(subset)
        lo, hi = bootstrap_classes(subset)
        verdict = class_verdict(mean, lo, hi)
        faster_a = sum(1 for r in subset if r["diff"] < 0.0)
        faster_b = sum(1 for r in subset if r["diff"] > 0.0)
        ties = len(subset) - faster_a - faster_b
        print(
            f"  {title} / {label}: {len(subset)} classes, weighted median difference "
            f"{mean:+.2f} ms, bootstrap 95% CI over classes [{lo:+.2f}, {hi:+.2f}] "
            f"-> {verdict}; A faster {faster_a}, B faster {faster_b}, ties {ties}"
        )
        if subset is uncapped:
            weight_total = sum(r["weight"] for r in subset)
            weighted_a = (
                sum(r["weight"] * r["median_a"] for r in subset) / weight_total
                if weight_total
                else float("nan")
            )
            weighted_b = (
                sum(r["weight"] * r["median_b"] for r in subset) / weight_total
                if weight_total
                else float("nan")
            )
            out.update(
                {
                    "verdict": verdict,
                    "mean": mean,
                    "lo": lo,
                    "hi": hi,
                    "covered": sum(r["n_a"] for r in subset),
                    "classes": len(subset),
                    "weighted_a": weighted_a,
                    "weighted_b": weighted_b,
                    "ratio": weighted_a / weighted_b if weighted_b else float("nan"),
                }
            )
            if len(subset) >= 3:
                leave_one_out = [
                    weighted_median_difference(
                        subset[:index] + subset[index + 1:]
                    )
                    for index in range(len(subset))
                ]
                p_value = sign_permutation_p(subset, mean)
                out["p"] = p_value
                print(
                    f"    leave-one-class-out weighted difference stays in "
                    f"[{min(leave_one_out):+.2f}, {max(leave_one_out):+.2f}] ms; "
                    f"sign-permutation p (one-sided) = {p_value:.4f}"
                )
    return out


def fingerprint_classes(
    run_a: Run, run_b: Run, states_a: dict[int, C6], states_b: dict[int, C6],
    direct_a: dict[int, float], direct_b: dict[int, float], groups: int = 20,
) -> dict:
    """Compare ms per scene shape (the C6 shape string) across both runs.

    This is NOT a paired comparison: it groups frames by shape, so it says
    "frames that draw this shape cost X in A and Y in B".  The two runs visit
    shapes with different frequency and in a different order, so the only
    claim it supports is a per-class one, and it is reported with a bootstrap
    over classes, not over frames (the frames inside a class are not samples
    of the same thing).

    Two cuts are printed: every direct sample, and only the samples drawn in a
    single SoC temperature band shared by both runs, which removes the drift
    between two consecutive sessions left on the same console.
    """
    print("=== MS PER SCENE SHAPE (unpaired, secondary) ===")
    rows, shapes_a, shapes_b = class_rows(
        states_a, states_b, direct_a, direct_b, groups
    )
    if not rows:
        print(f"no shape class has at least {groups} direct samples in both runs\n")
        return {"rows": [], "verdict": None, "mean": float("nan"),
                "lo": float("nan"), "hi": float("nan"), "covered": 0,
                "uncapped": 0, "band": None}
    covered_a = sum(r["n_a"] for r in rows)
    covered_b = sum(r["n_b"] for r in rows)
    print(
        f"shapes with >= {groups} direct samples in both runs: {len(rows)} of "
        f"{shapes_a} in A and {shapes_b} in B"
    )
    print(
        f"frames covered: {covered_a} of {len(direct_a)} A samples "
        f"({100.0 * covered_a / len(direct_a):.1f}%), {covered_b} of "
        f"{len(direct_b)} B samples ({100.0 * covered_b / len(direct_b):.1f}%)"
    )
    print_class_rows(rows)
    result = print_class_summary("every sample", rows)

    # Same-temperature cut: only frames the two runs drew inside one SoC band.
    band = pick_common_soc_band(run_a, run_b, states_a, states_b, direct_a, direct_b)
    if band is not None:
        low, high = band
        band_rows, _, _ = class_rows(
            states_a, states_b,
            restrict_to_soc(run_a, states_a, direct_a, low, high),
            restrict_to_soc(run_b, states_b, direct_b, low, high),
            groups,
        )
        if band_rows:
            print_class_rows(band_rows, limit=8)
            band_result = print_class_summary(
                f"same SoC band {low:g}..{high:g} C", band_rows
            )
            result["band"] = band_result
    print(
        "  caveats: unpaired, classes visited with different frequency and order, "
        "the shape does not capture the draw list (the same shape can carry "
        "different geometry), and a class whose frames sit on the display cap "
        "carries no CPU information."
    )
    print()
    return result


def restrict_to_soc(
    run: Run, states: dict[int, C6], series: dict[int, float],
    low: float, high: float,
) -> dict[int, float]:
    marks = soc_marks(run)
    if not marks:
        return {}
    t0 = run.c6[0].ts
    out: dict[int, float] = {}
    for frame, ms in series.items():
        soc = soc_at(marks, states[frame].ts - t0)
        if soc is not None and low <= soc < high:
            out[frame] = ms
    return out


def pick_common_soc_band(
    run_a: Run, run_b: Run, states_a: dict[int, C6], states_b: dict[int, C6],
    direct_a: dict[int, float], direct_b: dict[int, float],
) -> tuple[float, float] | None:
    """The 1 degree band where both runs have the most direct samples.

    A band where one run has 20 samples and the other 4000 describes two
    different stretches of the game, so the band is chosen by the SMALLER of
    the two counts, never by the sum.
    """
    best = None
    start = 30.0
    while start + 1.0 <= 50.0:
        low, high = start, start + 1.0
        n_a = len(restrict_to_soc(run_a, states_a, direct_a, low, high))
        n_b = len(restrict_to_soc(run_b, states_b, direct_b, low, high))
        score = min(n_a, n_b)
        if score >= 400 and (best is None or score > best[0]):
            best = (score, low, high)
        start += 0.5
    return (best[1], best[2]) if best else None


def soc_marks(run: Run) -> list[tuple[float, float]]:
    """(session seconds, SoC C) at the end of every profiler report."""
    marks: list[tuple[float, float]] = []
    total = 0.0
    for rep in run.perfil:
        total += rep.dt_s
        if rep.soc_c is not None:
            marks.append((total, rep.soc_c))
    return marks


def soc_at(marks: list[tuple[float, float]], session_s: float) -> float | None:
    """SoC temperature reported for the report that covers session_s."""
    for end, soc in marks:
        if session_s <= end:
            return soc
    return marks[-1][1] if marks else None


def print_thermal_drift(run_a: Run, run_b: Run) -> None:
    """Median ms per third of each session, per SoC band, and the SoC range.

    The console is a handheld whose SoC heats up during the session, and the
    two captures are consecutive.  A build measured on a hotter console is
    penalised for that alone, so the frame time is also sliced by SoC
    temperature: frames drawn at the same temperature are the fairest
    comparison this data allows.
    """
    print("=== DRIFT AND THERMAL CONFOUNDERS ===")
    bands = [(0.0, 39.0), (39.0, 40.0), (40.0, 41.0), (41.0, 42.0), (42.0, 99.0)]
    # The "0..39 C" band is the boot and the first seconds: it is reported for
    # completeness but it is not a gameplay comparison.
    for run in (run_a, run_b):
        direct, _, _ = build_series(run.c6)
        states = build_frame_states(run.c6)
        if not direct:
            continue
        t0 = run.c6[0].ts
        t1 = run.c6[-1].ts
        span = max(t1 - t0, 1e-9)
        thirds: dict[int, list[float]] = {0: [], 1: [], 2: []}
        for frame, ms in direct.items():
            fraction = (states[frame].ts - t0) / span
            thirds[min(2, int(fraction * 3))].append(ms)
        parts = []
        for index in range(3):
            values = thirds[index]
            parts.append(
                f"third {index + 1} {statistics.median(values):6.2f} ms (n={len(values)})"
                if values
                else f"third {index + 1} n/a"
            )
        socs = [r.soc_c for r in run.perfil if r.soc_c is not None]
        soc_text = (
            f"; SoC {min(socs):.1f}..{max(socs):.1f} C (median {statistics.median(socs):.1f})"
            if socs
            else ""
        )
        print(f"run {run.label}: " + " | ".join(parts) + soc_text)

    print("median ms of direct frames, by SoC band (the fairest like-for-like cut):")
    for low, high in bands:
        cells = []
        counts = []
        for run in (run_a, run_b):
            direct, _, _ = build_series(run.c6)
            states = build_frame_states(run.c6)
            marks = soc_marks(run)
            values = []
            for frame, ms in direct.items():
                soc = soc_at(marks, states[frame].ts - run.c6[0].ts)
                if soc is not None and low <= soc < high:
                    values.append(ms)
            counts.append(len(values))
            if values:
                cells.append(
                    f"{run.label} {statistics.median(values):6.2f} ms (n={len(values)})"
                )
            else:
                cells.append(f"{run.label} n/a")
        note = ""
        if counts[0] and counts[1]:
            ratio = max(counts) / min(counts)
            if ratio >= 1.5:
                note = (
                    f"  <- sample counts differ {ratio:.1f}x, so the two sides of this "
                    f"band are mostly different content"
                )
        print(f"  SoC {low:g}..{high:g} C: " + " | ".join(cells) + note)
    print(
        "  read this before trusting any difference: the two runs are ~9 minutes each "
        "and the SoC heats up across them, so a later or hotter window is penalised. "
        "A band with very different sample counts covered different content."
    )
    print()


def print_profiler_series(run_a: Run, run_b: Run) -> None:
    print("=== PER-10 s PROFILER SERIES (rex/rex_perfil.log) ===")
    if not run_a.perfil and not run_b.perfil:
        print("no profiler reports\n")
        return
    print(
        "idx    A_time  A_mode    A_fps A_cpu |   B_time  B_mode    B_fps B_cpu"
    )
    t_a = 0.0
    t_b = 0.0
    total = max(len(run_a.perfil), len(run_b.perfil))
    for index in range(total):
        if index < len(run_a.perfil):
            rep = run_a.perfil[index]
            t_a += rep.dt_s
            a_cell = f"{t_a:8.1f}  {rep.mode:8s} {rep.fps:6.1f} {rep.cpu:4d}%"
        else:
            a_cell = " " * 33
        if index < len(run_b.perfil):
            rep = run_b.perfil[index]
            t_b += rep.dt_s
            b_cell = f"{t_b:8.1f}  {rep.mode:8s} {rep.fps:6.1f} {rep.cpu:4d}%"
        else:
            b_cell = ""
        print(f"{index:3d}  {a_cell} | {b_cell}")

    # Coarse lag correlation of the game-fps series, aligned by report index on
    # the FULL sequences (boot and loading reports included, or the indices
    # stop meaning the same elapsed time).  Only a sanity diagnostic: 10 s
    # windows are far too coarse to prove a content match.
    series_a = [r.fps for r in run_a.perfil]
    series_b = [r.fps for r in run_b.perfil]
    best = (float("-inf"), 0, 0)
    for lag in range(-10, 11):
        xs: list[float] = []
        ys: list[float] = []
        for i, value in enumerate(series_a):
            j = i + lag
            if 0 <= j < len(series_b):
                xs.append(value)
                ys.append(series_b[j])
        if len(xs) >= 10 and any(x > 0.0 for x in xs) and any(y > 0.0 for y in ys):
            r = pearson(xs, ys)
            if not math.isnan(r) and r > best[0]:
                best = (r, lag, len(xs))
    zero_lag = None
    if len(series_a) > 10 and len(series_b) > 10:
        n = min(len(series_a), len(series_b))
        zero_lag = pearson(series_a[:n], series_b[:n])
    if best[0] != float("-inf"):
        print(
            f"coarse lag scan of the game-fps series (full report index): best lag "
            f"{best[1]:+d} reports, r = {best[0]:.3f} (n={best[2]}); "
            f"zero lag r = {zero_lag:.3f}"
        )
        print(
            "  a lag of k reports means the runs were doing different things k*~10 s "
            "apart; it is a route diagnostic, not a content match."
        )
    print()


def print_summary(
    run_a: Run, run_b: Run, direct_a: dict[int, float], direct_b: dict[int, float],
    blocks: list[AlignedBlock],
    classes: dict,
) -> None:
    print("=== SUMMARY ===")
    if direct_a and direct_b:
        s_a = summarize_ms(direct_a)
        s_b = summarize_ms(direct_b)
        print(
            f"whole-run direct median ms: A {s_a['ms_median']:.2f} / B "
            f"{s_b['ms_median']:.2f} -> difference "
            f"{s_a['ms_median'] - s_b['ms_median']:+.2f} ms, ratio "
            f"{s_a['ms_median'] / s_b['ms_median']:.3f} (different content windows: "
            f"descriptive only)"
        )
        print(
            f"whole-run direct mean ms:   A {s_a['ms_mean']:.2f} / B "
            f"{s_b['ms_mean']:.2f} -> difference "
            f"{s_a['ms_mean'] - s_b['ms_mean']:+.2f} ms (descriptive only)"
        )
    usable = [
        b for b in blocks
        if b.paired is not None and b.paired.n >= VERDICT_MIN_PAIRS
    ]

    print("evidence 1 - content-aligned blocks (identical whole fingerprint):")
    if not usable:
        print(
            f"  NOT COMPARABLE: no content-aligned block has at least "
            f"{VERDICT_MIN_PAIRS} paired direct samples."
        )
    else:
        verdicts = [paired_sign_verdict(b.paired) for b in usable]  # type: ignore[arg-type]
        for block, verdict in zip(usable, verdicts):
            paired = block.paired
            assert paired is not None
            print(
                f"  offset {block.offset:+6d}  A {block.start_a}..{block.end_a}  "
                f"n={paired.n}  median A/B {paired.median_a:.1f}/{paired.median_b:.1f}  "
                f"mean diff {paired.mean_diff:+.2f} ms "
                f"[{paired.mean_ci_lo:+.2f}, {paired.mean_ci_hi:+.2f}]  -> {verdict}"
            )
        capped_blocks = [
            b for b in usable
            if b.paired is not None
            and b.paired.median_a <= CAP_MS
            and b.paired.median_b <= CAP_MS
        ]
        if len(capped_blocks) == len(usable) and usable:
            print(
                f"  every one of those blocks runs at the 60 Hz display cap "
                f"(median <= {CAP_MS:g} ms in both runs): they prove the two builds "
                f"are equal there, not that neither is faster elsewhere."
            )

    print("evidence 2 - ms per scene shape (unpaired, per class of scene):")
    rows = classes.get("rows") or []
    class_verdict = classes.get("verdict")
    class_mean = classes.get("mean", float("nan"))
    class_lo = classes.get("lo", float("nan"))
    class_hi = classes.get("hi", float("nan"))
    class_covered = classes.get("covered", 0)
    class_count = classes.get("classes", 0)
    band = classes.get("band") or {}
    if not rows:
        print("  no shape class has enough direct samples in both runs")
    else:
        print(
            f"  every sample, uncapped: weighted median difference {class_mean:+.2f} ms, "
            f"bootstrap 95% CI over classes [{class_lo:+.2f}, {class_hi:+.2f}] "
            f"-> {class_verdict}; {class_count} classes, {class_covered} A frames"
        )
    if band:
        print(
            f"  same SoC band, uncapped: weighted median difference "
            f"{band['mean']:+.2f} ms, bootstrap 95% CI over classes "
            f"[{band['lo']:+.2f}, {band['hi']:+.2f}] -> {band['verdict']}; "
            f"{band['classes']} classes, {band['covered']} A frames; weighted medians "
            f"A {band['weighted_a']:.2f} / B {band['weighted_b']:.2f} ms, ratio "
            f"{band['ratio']:.4f} ({100.0 * (band['ratio'] - 1.0):+.2f}%)"
        )

    capped_only = bool(usable) and all(
        b.paired is not None
        and b.paired.median_a <= CAP_MS
        and b.paired.median_b <= CAP_MS
        for b in usable
    )
    if not usable:
        print(
            "OVERALL: NOT COMPARABLE -- no content-aligned block is big enough. "
            "Do not quote the raw paired medians as a build result."
        )
    elif capped_only and not band:
        print(
            f"OVERALL: INDISTINGUISHABLE. The only content-aligned blocks that are "
            f"large enough ({len(usable)}) are pinned to the display cap, and there is "
            f"no shape-class cut to add information."
        )
    elif capped_only and band.get("verdict") == "indistinguishable":
        print(
            "OVERALL: INDISTINGUISHABLE. Aligned blocks are pinned to the display cap, "
            "and the scene-shape classes do not separate the builds either."
        )
    elif capped_only and band.get("verdict") in ("A faster", "B faster"):
        print(
            f"OVERALL: {band['verdict']} on scene-shape classes "
            f"({band['mean']:+.2f} ms, 95% CI [{band['lo']:+.2f}, {band['hi']:+.2f}]); "
            f"the content-aligned blocks are all at the display cap and cannot "
            f"confirm it."
        )
    elif all(v == "A faster" for v in verdicts):
        print(
            f"OVERALL: A faster in all {len(usable)} content-aligned block(s), "
            f"mean differences between "
            f"{min(b.paired.mean_diff for b in usable):+.2f} and "  # type: ignore[union-attr]
            f"{max(b.paired.mean_diff for b in usable):+.2f} ms."  # type: ignore[union-attr]
        )
    elif all(v == "B faster" for v in verdicts):
        print(
            f"OVERALL: B faster in all {len(usable)} content-aligned block(s), "
            f"mean differences between "
            f"{min(b.paired.mean_diff for b in usable):+.2f} and "  # type: ignore[union-attr]
            f"{max(b.paired.mean_diff for b in usable):+.2f} ms."  # type: ignore[union-attr]
        )
    elif all(v == "indistinguishable" for v in verdicts):
        any_capped = any(
            b.paired is not None
            and b.paired.median_a <= CAP_MS
            and b.paired.median_b <= CAP_MS
            for b in usable
        )
        cap_note = (
            "some of those blocks sit on the display cap, so they could only have "
            "detected a large regression; the rest are above it."
            if any_capped
            else "none of those blocks sits on the display cap."
        )
        print(
            f"OVERALL: INDISTINGUISHABLE in all {len(usable)} content-aligned block(s) "
            f"with at least {VERDICT_MIN_PAIRS} pairs; {cap_note}"
        )
    else:
        print(
            f"OVERALL: MIXED across the {len(usable)} content-aligned block(s): "
            + ", ".join(f"offset {b.offset:+d} {v}" for b, v in zip(usable, verdicts))
            + ". The route changed between blocks; do not average them into one number."
        )
    print(
        "  confounders that remain: the C6 series is sampled (not per frame), "
        f"intervals over {MAX_GAP_MS / 1000.0:g} s are cut, the display cap hides CPU "
        "cost, the route differs outside the aligned blocks, the profiler's "
        "per-frame block reads zero, and there is one session per build."
    )
    print()


def report(folder_a: Path, folder_b: Path) -> None:
    print("comparar_consola.py - cod2 console A/B by frame and scene fingerprint")
    print("all numbers come from the logs in the two folders; nothing is invented")
    print()
    run_a = load_run(folder_a, "A")
    run_b = load_run(folder_b, "B")
    for label, run in (("A", run_a), ("B", run_b)):
        if not run.files or run.files[0].first_ts is None:
            print(f"WARNING: {label} has no timestamped log lines")
    print_run(run_a)
    print_run(run_b)

    direct_a, interp_a, _ = build_series(run_a.c6)
    direct_b, interp_b, _ = build_series(run_b.c6)
    states_a = build_frame_states(run_a.c6)
    states_b = build_frame_states(run_b.c6)

    print_raw_match(run_a, run_b, states_a, states_b, direct_a, direct_b, interp_a, interp_b)
    blocks = aligned_blocks(run_a, run_b, states_a, states_b, direct_a, direct_b)
    print_alignment(run_a, run_b, states_a, states_b, blocks)
    classes = fingerprint_classes(
        run_a, run_b, states_a, states_b, direct_a, direct_b
    )
    print_thermal_drift(run_a, run_b)
    print_profiler_series(run_a, run_b)
    print_summary(run_a, run_b, direct_a, direct_b, blocks, classes)


# ---------------------------------------------------------------------------
# Self-check
# ---------------------------------------------------------------------------


def _write_log(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for line in lines:
            fh.write(line + "\n")


def _c6_line(ts: str, frame: int, shape: str, passes: int, z: int = 0,
             clears: int = 0, nodepth: int = 0) -> str:
    return (
        f"[{ts}] [info] [core] [t1] [nativo] C6 forma del fotograma {frame}: "
        f"{shape} ({passes} pases de escena, {z} escritores de Z, {clears} borrados, "
        f"0 de ellos fuera del pre-pase, {nodepth} pases sin profundidad)"
    )


def _sec(base: float, offset: float) -> str:
    return fmt_ts(base + offset)


def autotest() -> int:
    """Synthetic pair of tiny runs; asserts parser, series, fingerprint and pairing."""
    checks = 0
    with tempfile.TemporaryDirectory(prefix="cod2_comparar_") as tmp:
        root = Path(tmp)
        folder_a = root / "run_a"
        folder_b = root / "run_b"
        base = parse_ts("2024-01-22 10:00:00.000")

        # ---- run A: 45 frames, 50 ms each, one 2-frame gap (frame 21 absent),
        #      one 6 s gap between frames 16 and 17, rotation after frame 12.
        #      Frames 1..12 in the old part, 13..45 in the continuation.
        # The shape is opaque to the parser (the real alphabet is P/c/Z/C/x);
        # unique tokens make the synthetic offset unambiguous.
        frames_a = list(range(1, 46))
        frames_a.remove(21)  # force a 2-frame C6 gap: 20 -> 22
        shapes = {frame: f"S{frame}" for frame in frames_a}
        passes = {frame: 1 + (frame % 7) for frame in frames_a}
        lines_old_a = [
            f"[{_sec(base, 0.0)}] [info] [core] [t1] boot",
        ]
        time_a: dict[int, float] = {}
        for frame in frames_a:
            t = 1.0 + 0.050 * (frame - 1) + (6.0 if frame >= 17 else 0.0)
            time_a[frame] = t
            line = _c6_line(_sec(base, t), frame, shapes[frame], passes[frame],
                            z=frame, clears=1 if frame % 5 == 0 else 0,
                            nodepth=0)
            if frame <= 12:
                lines_old_a.append(line)
        lines_new_a = [
            f"[{_sec(base, time_a[13])}] [info] [core] [t1] [tiron] esperas (ms): boundary",
        ]
        for frame in frames_a:
            if frame <= 12:
                continue
            lines_new_a.append(
                _c6_line(_sec(base, time_a[frame]), frame, shapes[frame],
                         passes[frame], z=frame,
                         clears=1 if frame % 5 == 0 else 0,
                         nodepth=0)
            )
        # slow line for frame 15 (70 ms) and a manual FPS block
        lines_new_a.append(
            f"[{_sec(base, time_a[15])}] [info] [core] [t1] [tiron] fotograma de 70.0 ms "
            f"(GPU 20.0 reales, grabar 5.0): 10 copias, 2 borrados"
        )
        lines_new_a.append(
            f"[{_sec(base, time_a[16])}] [info] [core] [t1] [nativo] ======== DIAGNOSTICO DE FPS "
            f"(pedido a mano) ========"
        )
        lines_new_a.append(
            f"[{_sec(base, time_a[16])}] [info] [core] [t1] [nativo] fotograma 45.0 ms "
            f"(22.2 fps) sobre 40 fotogramas en 1.8 s; GPU ocupada 20.00 ms por fotograma "
            f"(44 % del tiempo), hueco entre trabajos 20.00 ms"
        )
        _write_log(folder_a / "cod2_001.1.log", lines_old_a)
        _write_log(folder_a / "cod2_001.log", lines_new_a)
        # Reversed mtimes: proves the chronology is internal, not file time.
        now = datetime.datetime.now().timestamp()
        os.utime(folder_a / "cod2_001.1.log", (now, now))
        os.utime(folder_a / "cod2_001.log", (now - 1000.0, now - 1000.0))
        _write_log(
            folder_a / "rex" / "rex_perfil.log",
            [
                "==== 0.0 s | modo: arranque | juego 0.0 fps | CPU total 0%",
                "     por fotograma: 0 dibujados | tijera 0.0 pantallas",
                "     gpu: 0.0 ms por fotograma ocupada, 0 % del tiempo",
                "     relojes: CPU 1020.0 MHz, GPU 460.8 MHz, memoria 2131.2 MHz "
                "| nucleos del proceso 3 (mascara 0x7) | SoC 35.0 C, placa 35.0 C",
                "==== 10.0 s | modo: normal | juego 25.0 fps | CPU total 200%",
                "     por fotograma: 0 dibujados | tijera 0.0 pantallas",
                "     gpu: 0.0 ms por fotograma ocupada, 0 % del tiempo",
                "     relojes: CPU 1020.0 MHz, GPU 460.8 MHz, memoria 2131.2 MHz "
                "| nucleos del proceso 3 (mascara 0x7) | SoC 36.0 C, placa 36.0 C",
            ],
        )

        # ---- run B: the same content at 60 ms/frame, frames shifted +5.
        #      B frame n+5 shows A frame n.  Rotation after B frame 17.
        time_b: dict[int, float] = {}
        for frame in frames_a:
            time_b[frame + 5] = 1.0 + 0.060 * (frame - 1) + (6.0 if frame >= 17 else 0.0)
        lines_old_b = [f"[{_sec(base, 0.0)}] [info] [core] [t1] boot"]
        lines_new_b = []
        for frame in frames_a:
            target = frame + 5
            t = time_b[target]
            line = _c6_line(_sec(base, t), target, shapes[frame],
                            passes[frame], z=frame,
                            clears=1 if frame % 5 == 0 else 0,
                            nodepth=0)
            (lines_old_b if target <= 17 else lines_new_b).append(line)
        if not lines_new_b:
            lines_new_b.append(f"[{_sec(base, 1.0)}] [info] [core] [t1] boot")
        _write_log(folder_b / "cod2_001.1.log", lines_old_b)
        _write_log(folder_b / "cod2_001.log", lines_new_b)
        _write_log(
            folder_b / "rex" / "rex_perfil.log",
            [
                "==== 0.0 s | modo: arranque | juego 0.0 fps | CPU total 0%",
                "     relojes: CPU 1020.0 MHz, GPU 460.8 MHz, memoria 2131.2 MHz "
                "| nucleos del proceso 3 (mascara 0x7) | SoC 35.0 C, placa 35.0 C",
                "==== 10.0 s | modo: normal | juego 30.0 fps | CPU total 200%",
                "     relojes: CPU 1020.0 MHz, GPU 460.8 MHz, memoria 2131.2 MHz "
                "| nucleos del proceso 3 (mascara 0x7) | SoC 36.0 C, placa 36.0 C",
            ],
        )

        # ---- parse
        run_a = load_run(folder_a, "A")
        run_b = load_run(folder_b, "B")
        assert [f.path.name for f in run_a.files] == ["cod2_001.1.log", "cod2_001.log"]
        assert [c.frame for c in run_a.c6] == frames_a, [c.frame for c in run_a.c6]
        assert [c.frame for c in run_b.c6] == [f + 5 for f in frames_a]
        checks += 4

        # 2-frame gap 20 -> 22 must be interpolated as two 50 ms halves,
        # and frame 21 must have no direct measurement.
        direct_a, interp_a, counters = build_series(run_a.c6)
        assert 20 in direct_a and abs(direct_a[20] - 50.0) < 0.01
        assert 21 not in direct_a
        assert 21 in interp_a and abs(interp_a[21] - 50.0) < 0.01
        assert 22 in interp_a and abs(interp_a[22] - 50.0) < 0.01
        assert counters["non_consecutive_gaps"] == 1
        checks += 5

        # The 6 s jump between frames 16 and 17 is skipped.
        assert counters["long_gaps_skipped"] == 1
        assert 17 not in direct_a
        assert 18 in direct_a and abs(direct_a[18] - 50.0) < 0.01
        checks += 3

        # Rotation join: the continuation starts at frame 13, and the boundary
        # timestamp tie keeps the old part's line first.
        continuation_first = run_a.c6[12]
        assert continuation_first.frame == 13
        checks += 1

        # Statistics
        summary_a = summarize_ms(direct_a)
        assert abs(summary_a["ms_median"] - 50.0) < 0.01
        assert abs(summary_a["ms_p5"] - 50.0) < 0.01
        checks += 2

        # Tiron, diag, profiler
        assert len(run_a.tiron) == 1 and abs(run_a.tiron[0].ms - 70.0) < 1e-6
        assert len(run_a.diag) == 1 and abs(run_a.diag[0].fps - 22.2) < 1e-6
        assert len(run_a.perfil) == 2
        assert run_a.perfil[1].fps == 25.0 and run_a.perfil[1].cpu == 200
        assert run_a.perfil_pf_total == 2 and run_a.perfil_pf_zero == 2
        checks += 5

        # Fingerprint states and raw pairing
        states_a = build_frame_states(run_a.c6)
        states_b = build_frame_states(run_b.c6)
        assert states_a[10].fingerprint() == states_b[15].fingerprint()
        direct_b, _, _ = build_series(run_b.c6)
        common = sorted(set(direct_a) & set(direct_b))
        result = paired_stats([(direct_a[n], direct_b[n]) for n in common])
        assert result.n >= 10
        assert abs(result.median_a - 50.0) < 0.01
        assert abs(result.median_b - 60.0) < 0.01
        assert abs(result.median_diff + 10.0) < 0.02
        assert result.faster_a > result.faster_b
        checks += 6

        # Content alignment must find the +5 offset with a 21-frame exact run
        # (frames 1..21; frame 22 is the last one and has no following boundary).
        blocks = aligned_blocks(
            run_a, run_b, states_a, states_b, direct_a, direct_b
        )
        assert blocks, "alignment found no block"
        best = blocks[0]
        assert best.offset == 5, best.offset
        assert best.length >= 20, best.length
        assert best.pairs and len(best.pairs) > 15
        block_result = paired_stats(best.pairs)
        assert abs(block_result.median_a - 50.0) < 0.01
        assert abs(block_result.median_b - 60.0) < 0.01
        checks += 7

        # Sampled fingerprint agreement at the true offset is 1.0.
        rate, total = sampled_match(states_a, states_b, 5, stride=1, exact=True)
        assert total > 15 and rate == 1.0
        checks += 1

        # Shape classes: every frame in this synthetic pair has its own shape,
        # so with groups=1 every class exists on both sides, A is 50 ms and B is
        # 60 ms in every one of them -> one row per shape, all differences -10.
        rows, shapes_a, shapes_b = class_rows(
            states_a, states_b, direct_a, direct_b, groups=1
        )
        shapes_in_a = {states_a[f].shape for f in direct_a}
        assert shapes_a == len(shapes_in_a), (shapes_a, len(shapes_in_a))
        assert rows, "class_rows returned nothing"
        assert len(rows) == len(shapes_in_a & {states_b[f].shape for f in direct_b})
        assert all(abs(r["diff"] + 10.0) < 0.02 for r in rows)
        assert all(r["n_a"] == 1 and r["n_b"] == 1 for r in rows)
        checks += 5

        mean = weighted_median_difference(rows)
        assert abs(mean + 10.0) < 0.02, mean
        lo, hi = bootstrap_classes(rows, resamples=200)
        assert lo <= mean <= hi, (lo, mean, hi)
        assert class_verdict(mean, lo, hi) == "A faster"
        p_value = sign_permutation_p(rows, mean, resamples=200)
        assert 0.0 < p_value <= 1.0, p_value
        checks += 5

        # A class on the display cap must be flagged and must not enter the
        # uncapped result: 17 ms in both runs carries no CPU information.
        capped_rows = [
            {
                "shape": "capped",
                "n_a": 500,
                "n_b": 500,
                "median_a": 17.0,
                "median_b": 17.0,
                "diff": 0.0,
                "weight": 500,
                "capped": True,
            }
        ] + rows
        uncapped = [r for r in capped_rows if not r["capped"]]
        assert len(uncapped) == len(rows)
        assert weighted_median_difference(uncapped) == mean
        checks += 3

        # SoC restriction: only frames inside the requested band survive.  The
        # synthetic profiler reports SoC 35 C at t=0 and 36 C after, and every
        # frame is recorded after t=0, so all frames land in the 36..37 C band.
        marks = soc_marks(run_a)
        assert len(marks) == 2, marks
        assert marks[0] == (0.0, 35.0) and marks[1] == (10.0, 36.0), marks
        early_band = restrict_to_soc(run_a, states_a, direct_a, 35.0, 36.0)
        assert early_band == {}, early_band
        in_band = restrict_to_soc(run_a, states_a, direct_a, 36.0, 37.0)
        assert in_band, "no frames in the 36..37 C band"
        assert set(in_band) == set(direct_a)
        assert all(
            soc_at(marks, states_a[f].ts - run_a.c6[0].ts) == 36.0 for f in in_band
        )
        out_of_band = restrict_to_soc(run_a, states_a, direct_a, 90.0, 99.0)
        assert out_of_band == {}
        checks += 6

        # Ring lines: a draw count far from any C6 line must not be mapped.
        # The 6 s gap between frames 16 and 17 is the natural place to put a
        # ring line that no frame can claim: 0.5 s after frame 17 starts, the
        # last C6 line is frame 16, 5.5 s away.
        ring_run = Run(label="ring", folder=folder_a, c6=run_a.c6)
        frame_17 = next(c for c in run_a.c6 if c.frame == 17)
        ring_run.anillo = [
            Anillo(ts=run_a.c6[3].ts + 0.001, draws=111, work_ms=1.0),  # 1 ms: kept
            Anillo(ts=frame_17.ts - 0.500, draws=222, work_ms=2.0),     # 5.5 s: dropped
        ]
        draws, lags = attach_ring_draws(ring_run)
        assert len(lags) == 2, lags
        assert lags[0] < RING_MATCH_MAX_LAG_MS <= lags[1], lags
        assert draws == {run_a.c6[3].frame: 111}, draws
        checks += 4

    print(f"autotest: OK ({checks} checks)")
    return 0


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Compare two cod2 console runs frame by frame and by scene fingerprint. "
            "Read the module docstring for the method."
        )
    )
    parser.add_argument("folder_a", nargs="?", help="first run folder (A)")
    parser.add_argument("folder_b", nargs="?", help="second run folder (B)")
    parser.add_argument(
        "--autotest",
        action="store_true",
        help="run the synthetic self-check (no console needed)",
    )
    args = parser.parse_args(argv)
    if args.autotest:
        return autotest()
    if not args.folder_a or not args.folder_b:
        parser.error("two run folders are required (or use --autotest)")
    if not Path(args.folder_a).is_dir() or not Path(args.folder_b).is_dir():
        parser.error("both arguments must be existing folders")
    report(Path(args.folder_a), Path(args.folder_b))
    return 0


if __name__ == "__main__":
    sys.exit(main())
