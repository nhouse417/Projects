"""A4: how well the fusion pipeline localizes objects, against KITTI's labels.

Reads one recording per sequence (made by eval.launch.py: `ros2 bag record` of
/detector/detections and /fusion/detections_3d during a headless fusion run),
matches the detections to KITTI's labels frame by frame, and reports:

- position, range and lateral error of each matched detection, by distance
  and by KITTI occlusion level
- the near-surface offset: LiDAR hits the side of an object that faces the
  sensor, while KITTI's position is the center of its 3D box
- how many labeled objects the detector missed, and how many matched
  detections got no 3D position for lack of LiDAR points

    pixi run eval 0000 0016 0011
"""

from __future__ import annotations

import argparse
import math
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from rosbags.rosbag2 import Reader

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kitti_to_bag as k2b  # noqa: E402
from kitti_to_bag import Label  # noqa: E402

Box = tuple[float, float, float, float]  # left, top, right, bottom (px), as in KITTI labels

TOPIC_DETECTIONS = "/detector/detections"
TOPIC_DETECTIONS_3D = "/fusion/detections_3d"

EVAL_CLASSES = ("Car", "Pedestrian")
# Labels of a similar class. A detection on one is neither a hit nor a false
# positive, as in KITTI's own evaluation. Cyclist is not a neighbor of
# Pedestrian there, so a cyclist detected as a person counts as a false positive.
NEIGHBOR_CLASSES = {"Car": ("Van",), "Pedestrian": ("Person_sitting",)}
IOU_THRESHOLD = 0.5
# An unmatched detection with at least this share of its own area inside a
# DontCare region is ignored rather than counted as a false positive.
DONTCARE_OVERLAP = 0.5
# Half-open bins [lo, hi) of the label's range (distance from the camera), in meters.
RANGE_BINS = ((0.0, 10.0), (10.0, 20.0), (20.0, 40.0), (40.0, math.inf))
RANGE_BIN_NAMES = ("0–10 m", "10–20 m", "20–40 m", "40+ m")
# KITTI occlusion levels.
OCCLUSION_NAMES = ("0 fully visible", "1 partly occluded", "2 largely occluded", "3 unknown")


@dataclass
class Prediction:
    """One 2D detection and, if the fusion node found enough LiDAR points in
    its box, the 3D position it gave it."""
    cls: str                      # "Car" or "Pedestrian"
    score: float
    box: Box
    position: np.ndarray | None   # camera_02 (m); None: too few LiDAR points


@dataclass
class FrameMatch:
    """How one frame's predictions and labels were paired. All entries are
    indices into the frame's prediction or label list."""
    pairs: list[tuple[int, int]]  # (prediction, label)
    false_positives: list[int]    # predictions
    ignored: list[int]            # predictions on a DontCare region or a neighbor-class label
    missed: list[int]             # Car and Pedestrian labels that no prediction matched


@dataclass
class Errors:
    """A predicted position p against a label's box center g, both in camera_02."""
    position: float  # |p - g| (m)
    range: float     # |p| - |g| (m), negative when the prediction is nearer than the center
    lateral: float   # length of the part of p - g across the line of sight to g (m)


@dataclass
class Summary:
    """Summarizes statistics for pipeline."""
    count: int
    median: float      # of the signed values
    median_abs: float  # of the absolute values
    p90_abs: float     # of the absolute values


# --------------------------------------------------------------------------
# Core functions (yours). Each raises NotImplementedError until written; the
# tests in tests/test_eval_localization.py pin down the details.
# --------------------------------------------------------------------------

def intersection(a: Box, b: Box) -> float:
    """Area shared by two boxes. 0 when they don't overlap or only touch."""
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b

    iw = max(0.0, min(ax2, bx2) - max(ax1, bx1))
    ih = max(0.0, min(ay2, by2) - max(ay1, by1))
    return iw * ih


def iou(a: Box, b: Box) -> float:
    """Intersection over union of two boxes. 0 for boxes that only touch, and
    0 (not NaN) when the union has no area."""
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b

    inter_area = intersection(a, b)

    area_a = (ax2 - ax1) * (ay2 - ay1)
    area_b = (bx2 - bx1) * (by2 - by1)
    union_area = area_a + area_b - inter_area

    if union_area <= 0:
        return 0.0

    return inter_area / union_area


def match_frame(preds: Sequence[Prediction], labels: Sequence[Label],
                iou_threshold: float = IOU_THRESHOLD) -> FrameMatch:
    """Pair one frame's predictions with its labels, one to one.

    1. Candidates: every (prediction, label) pair of the same class (Car with
       Car, Pedestrian with Pedestrian) with iou >= iou_threshold.
    2. Greedy over the whole frame: take candidates in order of decreasing IoU,
       and keep a pair only if neither its prediction nor its label is taken.
    3. A prediction left over is `ignored` if it has iou >= iou_threshold with
       a label of a neighbor class (NEIGHBOR_CLASSES), or if at least
       DONTCARE_OVERLAP of its own area lies inside a DontCare label's box.
       Otherwise it's a false positive.
    4. Car and Pedestrian labels left over are `missed`. Labels of other
       classes (Van, Cyclist, DontCare, ...) are never missed.

    Whether a prediction has a 3D position doesn't affect matching.
    """
    candidates: list[tuple[float, int, int]] = []

    for pi, pred in enumerate(preds):
        for li, lab in enumerate(labels):
            if pred.cls != lab.type:
                continue
            overlap = iou(pred.box, lab.bbox)
            if overlap >= iou_threshold:
                candidates.append((overlap, pi, li))

    # highest IoU first so that each label goes to the prediction that overlaps it most
    candidates.sort(reverse=True)
    pairs: list[tuple[int, int]] = []
    used_preds: set[int] = set()
    used_labels: set[int] = set()

    for _, pi, li in candidates:
        if pi not in used_preds and li not in used_labels:
            pairs.append((pi, li))
            used_preds.add(pi)
            used_labels.add(li)

    false_positives: list[int] = []
    ignored: list[int] = []

    for pi, pred in enumerate(preds):
        if pi in used_preds:
            continue

        neighbors = NEIGHBOR_CLASSES.get(pred.cls, ())
        on_neighbor = any(lab.type in neighbors and iou(pred.box, lab.bbox) >= iou_threshold
                          for lab in labels)

        x1, y1, x2, y2 = pred.box
        pred_area = (x2 - x1) * (y2 - y1)
        in_dontcare = any(lab.type == "DontCare" and pred_area > 0 and
                          intersection(pred.box, lab.bbox) / pred_area >= DONTCARE_OVERLAP
                          for lab in labels)

        if on_neighbor or in_dontcare:
            ignored.append(pi)
        else:
            false_positives.append(pi)

    missed: list[int] = []

    for li, label in enumerate(labels):
        if li in used_labels:
            continue

        if label.type in EVAL_CLASSES:
            missed.append(li)

    return FrameMatch(pairs, false_positives, ignored, missed)


def gt_center_cam2(label: Label, cam2_offset: np.ndarray) -> np.ndarray:
    """Center of the label's 3D box in camera_02 (m).

    KITTI's `location` is the bottom center of the box in camera_rect, where
    y points down, and a camera_rect point moves to camera_02 by adding
    `cam2_offset` (kitti_to_bag.cam2_offset).
    """
    x, y, z = label.location
    return np.array([x, y - label.h / 2, z]) + cam2_offset


def localization_errors(p: np.ndarray, g: np.ndarray) -> Errors:
    """Errors of a predicted position p against a label's box center g."""
    g_hat = g / np.linalg.norm(g)
    d = p - g
    d_along = np.dot(d, g_hat) * g_hat
    lateral = np.linalg.norm(d - d_along)
    position = np.linalg.norm(d)
    near_or_far = np.linalg.norm(p) - np.linalg.norm(g)
    return Errors(position=position, range=near_or_far, lateral=lateral)


def ray_box_entry(direction: np.ndarray, center: np.ndarray,
                  size_lhw: tuple[float, float, float], rotation_y: float) -> float | None:
    """Distance from the camera origin along `direction` (any nonzero length)
    to where the ray first enters a label's 3D box, or None if it misses.

    The box is centered at `center` (camera_02) and extends l along its own x,
    h along its y and w along its z (KITTI devkit). It's turned by rotation_y
    about camera y: a point x_obj in the box's frame sits at
    center + R_y(rotation_y) @ x_obj, with
    R_y(t) = [[cos t, 0, sin t], [0, 1, 0], [-sin t, 0, cos t]].
    The camera is never inside a box.
    """
    d = direction / np.linalg.norm(direction)
    c = math.cos(rotation_y)
    s = math.sin(rotation_y)
    R = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    origin = -R.T @ center
    u = R.T @ d
    l, h, w = size_lhw
    half = (l/2, h/2, w/2)
    t_enter = -math.inf
    t_exit = math.inf

    for k in range(3):
        if u[k] == 0:
            # parallel to slab k: inside it for every t, or never
            if abs(origin[k]) > half[k]:
                return None
            continue

        t1 = (-half[k] - origin[k]) / u[k]
        t2 = (half[k] - origin[k]) / u[k]

        t_enter = max(t_enter, min(t1, t2))
        t_exit = min(t_exit, max(t1, t2))

    if t_enter > t_exit or t_exit < 0:
        return None

    return float(t_enter)


def percentile(sorted_values: Sequence[float], q: float) -> float:
    """Returns the nearest value at fraction q (0 to 1) of sorted_values."""
    index = math.floor(q * (len(sorted_values) - 1) + 0.5)
    return sorted_values[index]


def summarize(values: Sequence[float]) -> Summary:
    """Count, median of the signed values, and median and 90th percentile of
    their absolute values.

    Percentiles are nearest-rank, as in robust_depth: with the values sorted
    ascending, the one at index floor(q * (n - 1) + 0.5). (Python's round()
    rounds halves to even, so round(0.5) is 0.) Every statistic is NaN when
    there are no values.
    """
    if not values:
        return Summary(0, math.nan, math.nan, math.nan)

    median = percentile(sorted(values), 0.5)
    abs_sorted = sorted(abs(v) for v in values)
    median_abs = percentile(abs_sorted, 0.5)
    p90_abs = percentile(abs_sorted, 0.9)
    return Summary(len(values), median=median, median_abs=median_abs, p90_abs=p90_abs)


def range_bin(r: float) -> int:
    """Index into RANGE_BINS of the bin holding r (lo <= r < hi)."""
    for index, (lo, hi) in enumerate(RANGE_BINS):
        if lo <= r < hi:
            return index

    raise ValueError(f"range {r} m is outside RANGE_BINS")


# --------------------------------------------------------------------------
# Reading recordings and labels
# --------------------------------------------------------------------------

@dataclass
class Recording:
    """Predictions per frame from one fusion run."""
    frames: dict[int, list[Prediction]]
    # Frames with 2D detections but no 3D array: the fusion node never
    # processed them, so they're left out rather than counted as "no depth".
    unfused_frames: list[int]


def load_labels(path: Path) -> dict[int, list[Label]]:
    """KITTI label_02 file -> {frame: [Label]}, DontCare regions included."""
    return k2b.parse_labels(path, keep_dontcare=True)


def frame_of(stamp, start_time_s: int) -> int:
    """Frame index of a header stamp: the converter stamps frame k at
    start_time + k * 0.1 s."""
    ns = stamp.sec * 1_000_000_000 + stamp.nanosec - start_time_s * 1_000_000_000
    frame, rest = divmod(ns, k2b.FRAME_PERIOD_NS)
    if rest or frame < 0:
        raise ValueError(f"stamp {stamp.sec}.{stamp.nanosec:09d} is not on the bag's 10 Hz grid "
                         f"from {start_time_s} s")
    return frame


def read_recording(path: Path, start_time_s: int = k2b.DEFAULT_START_TIME_S) -> Recording:
    """Read a recording of /detector/detections and /fusion/detections_3d.

    Each 3D detection's `id` is the index of the 2D detection it came from;
    a 2D detection without a 3D one got no depth.
    """
    ts = k2b.make_typestore()
    msgs: dict[str, dict[int, object]] = {TOPIC_DETECTIONS: {}, TOPIC_DETECTIONS_3D: {}}
    with Reader(path) as reader:
        conns = [c for c in reader.connections if c.topic in msgs]
        for conn, _, raw in reader.messages(connections=conns):
            msg = ts.deserialize_cdr(raw, conn.msgtype)
            msgs[conn.topic].setdefault(frame_of(msg.header.stamp, start_time_s), msg)

    frames: dict[int, list[Prediction]] = {}
    unfused: list[int] = []
    for frame, msg_2d in sorted(msgs[TOPIC_DETECTIONS].items()):
        msg_3d = msgs[TOPIC_DETECTIONS_3D].get(frame)
        if msg_3d is None:
            unfused.append(frame)
            continue
        positions = {}
        for d in msg_3d.detections:
            if not d.id.isdigit():
                raise ValueError(f"{path}: frame {frame} has a 3D detection with id {d.id!r}; "
                                 "fusion_node must set it to the index of its 2D detection")
            p = d.bbox.center.position
            positions[int(d.id)] = np.array([p.x, p.y, p.z])
        preds = []
        for i, d in enumerate(msg_2d.detections):
            hyp = d.results[0].hypothesis
            cx, cy = d.bbox.center.position.x, d.bbox.center.position.y
            hw, hh = d.bbox.size_x / 2.0, d.bbox.size_y / 2.0
            preds.append(Prediction(hyp.class_id, hyp.score, (cx - hw, cy - hh, cx + hw, cy + hh),
                                    positions.get(i)))
        frames[frame] = preds
    return Recording(frames, unfused)


# --------------------------------------------------------------------------
# Evaluation
# --------------------------------------------------------------------------

@dataclass
class MatchedRow:
    """A label matched by a prediction."""
    seq: str
    frame: int
    cls: str
    occluded: int
    gt_range: float                # |label center| (m)
    errors: Errors | None          # None: the prediction got no depth
    # |p| minus where p's line of sight enters the label's box: the error
    # against the near surface the LiDAR sees. None without a depth, or if
    # that line of sight misses the box.
    surface_error: float | None


@dataclass
class MissedRow:
    """A Car or Pedestrian label no prediction matched."""
    seq: str
    frame: int
    cls: str
    occluded: int
    gt_range: float


@dataclass
class SequenceResult:
    seq: str
    frames: int                    # frames evaluated
    unfused_frames: list[int]
    matched: list[MatchedRow] = field(default_factory=list)
    missed: list[MissedRow] = field(default_factory=list)
    false_positives: Counter = field(default_factory=Counter)  # by class
    ignored: Counter = field(default_factory=Counter)          # by class


def evaluate(seq: str, recording: Recording, labels: dict[int, list[Label]],
             cam2_offset: np.ndarray) -> SequenceResult:
    """Match every recorded frame and collect one row per evaluated label."""
    result = SequenceResult(seq, len(recording.frames), recording.unfused_frames)
    for frame, preds in sorted(recording.frames.items()):
        frame_labels = labels.get(frame, [])
        m = match_frame(preds, frame_labels)
        for pi, li in m.pairs:
            lab, p = frame_labels[li], preds[pi].position
            g = gt_center_cam2(lab, cam2_offset)
            errors = surface_error = None
            if p is not None:
                errors = localization_errors(p, g)
                entry = ray_box_entry(p, g, (lab.l, lab.h, lab.w), lab.rotation_y)
                if entry is not None:
                    surface_error = float(np.linalg.norm(p)) - entry
            result.matched.append(MatchedRow(seq, frame, lab.type, lab.occluded,
                                             float(np.linalg.norm(g)), errors, surface_error))
        for li in m.missed:
            lab = frame_labels[li]
            g = gt_center_cam2(lab, cam2_offset)
            result.missed.append(MissedRow(seq, frame, lab.type, lab.occluded,
                                           float(np.linalg.norm(g))))
        result.false_positives.update(preds[i].cls for i in m.false_positives)
        result.ignored.update(preds[i].cls for i in m.ignored)
    return result


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------

def _num(x: float) -> str:
    return "–" if math.isnan(x) else f"{x:.2f}"


def _pct(part: int, whole: int) -> str:
    return "–" if whole == 0 else f"{100.0 * part / whole:.1f}%"


def _tables(title: str, names: Sequence[str], bin_of: Callable[[object], int],
            matched: list[MatchedRow], missed: list[MissedRow]) -> list[str]:
    """An error table and a miss table, one row per bin."""
    errors = ["", f"### {title}: localization error (m)", "",
              "| Bin | With depth | Position, median / p90 | Range, median | "
              "Range, median abs | Lateral, median | Range vs near surface, median |",
              "|---|---|---|---|---|---|---|"]
    misses = ["", f"### {title}: misses", "",
              "| Bin | Labels | Missed by the detector | Matched | Matched without depth |",
              "|---|---|---|---|---|"]
    for i, name in enumerate(names):
        rows = [m for m in matched if bin_of(m) == i]
        with_depth = [m for m in rows if m.errors is not None]
        n_missed = sum(1 for m in missed if bin_of(m) == i)
        pos = summarize([m.errors.position for m in with_depth])
        rng = summarize([m.errors.range for m in with_depth])
        lat = summarize([m.errors.lateral for m in with_depth])
        surf = summarize([m.surface_error for m in with_depth if m.surface_error is not None])
        errors.append(f"| {name} | {pos.count} | {_num(pos.median)} / {_num(pos.p90_abs)} | "
                      f"{_num(rng.median)} | {_num(rng.median_abs)} | {_num(lat.median)} | "
                      f"{_num(surf.median)} |")
        labels = len(rows) + n_missed
        no_depth = len(rows) - len(with_depth)
        misses.append(f"| {name} | {labels} | {n_missed} ({_pct(n_missed, labels)}) | "
                      f"{len(rows)} | {no_depth} ({_pct(no_depth, len(rows))}) |")
    return errors + misses


def format_report(results: Sequence[SequenceResult]) -> str:
    out = ["## Frames", "", "| Sequence | Frames evaluated | Frames without a fusion result |",
           "|---|---|---|"]
    out += [f"| {r.seq} | {r.frames} | {len(r.unfused_frames)} |" for r in results]

    matched = [m for r in results for m in r.matched]
    missed = [m for r in results for m in r.missed]
    out += ["", "## Detections", "",
            "| Class | Labels | Matched | Missed by the detector | Matched without depth | "
            "False positives | Ignored |",
            "|---|---|---|---|---|---|---|"]
    for cls in EVAL_CLASSES:
        n_matched = sum(1 for m in matched if m.cls == cls)
        n_missed = sum(1 for m in missed if m.cls == cls)
        no_depth = sum(1 for m in matched if m.cls == cls and m.errors is None)
        fp = sum(r.false_positives[cls] for r in results)
        ignored = sum(r.ignored[cls] for r in results)
        out.append(f"| {cls} | {n_matched + n_missed} | {n_matched} | {n_missed} | {no_depth} | "
                   f"{fp} | {ignored} |")

    for cls in EVAL_CLASSES:
        cls_matched = [m for m in matched if m.cls == cls]
        cls_missed = [m for m in missed if m.cls == cls]
        if not cls_matched and not cls_missed:
            continue
        out += ["", f"## {cls}"]
        out += _tables("By distance", RANGE_BIN_NAMES, lambda m: range_bin(m.gt_range),
                       cls_matched, cls_missed)
        out += _tables("By occlusion", OCCLUSION_NAMES, lambda m: m.occluded,
                       cls_matched, cls_missed)
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n", maxsplit=1)[0])
    ap.add_argument("sequences", nargs="+", help="sequence ids, e.g. 0000 0016")
    ap.add_argument("--results-dir", type=Path, default=Path("results"),
                    help="where eval.launch.py wrote the recordings (results/kitti_<seq>)")
    ap.add_argument("--kitti-root", type=Path, default=Path("data/kitti_tracking"))
    ap.add_argument("--split", default="training", choices=["training"])
    args = ap.parse_args(argv)

    split_dir = args.kitti_root / args.split
    results = []
    for seq in args.sequences:
        calib = k2b.parse_calib(split_dir / "calib" / f"{seq}.txt")
        labels = load_labels(split_dir / "label_02" / f"{seq}.txt")
        recording = read_recording(args.results_dir / f"kitti_{seq}")
        results.append(evaluate(seq, recording, labels, k2b.cam2_offset(calib)))
    print(format_report(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
