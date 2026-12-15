"""Tests for eval/eval_localization.py."""

import math
import sys
from pathlib import Path

import numpy as np
import pytest
from rosbags.rosbag2 import StoragePlugin, Writer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
import eval_localization as ev  # noqa: E402
from eval_localization import Prediction  # noqa: E402
from kitti_to_bag import Label  # noqa: E402  (eval_localization put tools/ on the path)

import kitti_to_bag as k2b  # noqa: E402


def label(type_="Car", bbox=(0.0, 0.0, 10.0, 10.0), location=(0.0, 1.5, 10.0),
          h=1.5, w=1.6, l=4.0, rotation_y=0.0, occluded=0):
    return Label(frame=0, track_id=0, type=type_, truncated=0.0, occluded=occluded, alpha=0.0,
                 bbox=bbox, h=h, w=w, l=l, location=location, rotation_y=rotation_y)


def pred(cls="Car", box=(0.0, 0.0, 10.0, 10.0), position=None, score=0.9):
    return Prediction(cls, score, box, None if position is None else np.array(position, float))


def as_sets(m):
    return set(m.pairs), set(m.false_positives), set(m.ignored), set(m.missed)


# --------------------------------------------------------------------------
# iou
# --------------------------------------------------------------------------

def test_iou_identical_is_one():
    assert ev.iou((0, 0, 10, 10), (0, 0, 10, 10)) == pytest.approx(1.0)


def test_iou_disjoint_is_zero():
    assert ev.iou((0, 0, 10, 10), (20, 20, 30, 30)) == 0.0


def test_iou_touching_edges_is_zero():
    assert ev.iou((0, 0, 10, 10), (10, 0, 20, 10)) == 0.0


def test_iou_partial_overlap():
    # 50 px² shared, 150 px² in the union.
    assert ev.iou((0, 0, 10, 10), (5, 0, 15, 10)) == pytest.approx(1 / 3)


def test_iou_contained_box():
    assert ev.iou((0, 0, 10, 10), (0, 0, 5, 10)) == pytest.approx(0.5)


def test_iou_zero_area_is_zero_not_nan():
    assert ev.iou((5, 5, 5, 5), (5, 5, 5, 5)) == 0.0


# --------------------------------------------------------------------------
# match_frame
# --------------------------------------------------------------------------

def test_match_same_class():
    m = ev.match_frame([pred("Car")], [label("Car")])
    assert as_sets(m) == ({(0, 0)}, set(), set(), set())


def test_match_needs_the_same_class():
    m = ev.match_frame([pred("Car")], [label("Pedestrian")])
    assert as_sets(m) == (set(), {0}, set(), {0})


def test_match_threshold_is_inclusive():
    lab = label(bbox=(0, 0, 10, 10))
    at = ev.match_frame([pred(box=(0, 0, 10, 5))], [lab])        # IoU 0.50
    below = ev.match_frame([pred(box=(0, 0, 10, 4.9))], [lab])   # IoU 0.49
    assert at.pairs == [(0, 0)]
    assert as_sets(below) == (set(), {0}, set(), {0})


def test_match_takes_highest_iou_not_input_order_or_score():
    lab = label(bbox=(0, 0, 10, 10))
    preds = [pred(box=(0, 0, 10, 6), score=0.9),   # IoU 0.6
             pred(box=(0, 0, 10, 9), score=0.5)]   # IoU 0.9
    m = ev.match_frame(preds, [lab])
    assert as_sets(m) == ({(1, 0)}, {0}, set(), set())


def test_match_is_one_to_one():
    labels = [label(bbox=(0, 0, 10, 10)), label(bbox=(1, 0, 11, 10))]
    m = ev.match_frame([pred(box=(0, 0, 10, 10))], labels)
    assert as_sets(m) == ({(0, 0)}, set(), set(), {1})


def test_match_is_greedy_over_the_whole_frame():
    # Prediction 0's best label is L0 (0.82), but prediction 1 overlaps L0
    # exactly. Taking pairs in IoU order over the frame gives two pairs;
    # letting each prediction (in input order) grab its best label gives one.
    preds = [pred(box=(0, 0, 10, 10)), pred(box=(1, 0, 11, 10))]
    labels = [label(bbox=(1, 0, 11, 10)),     # IoU 0.82 with pred 0, 1.0 with pred 1
              label(bbox=(-3, 0, 7, 10))]     # IoU 0.54 with pred 0, 0.43 with pred 1
    m = ev.match_frame(preds, labels)
    assert as_sets(m) == ({(1, 0), (0, 1)}, set(), set(), set())


def test_match_ignores_detections_on_neighbor_classes():
    m = ev.match_frame([pred("Car"), pred("Pedestrian", box=(20, 0, 30, 10))],
                       [label("Van"), label("Person_sitting", bbox=(20, 0, 30, 10))])
    assert as_sets(m) == (set(), set(), {0, 1}, set())


def test_match_cyclist_is_not_a_neighbor_of_pedestrian():
    m = ev.match_frame([pred("Pedestrian")], [label("Cyclist")])
    assert as_sets(m) == (set(), {0}, set(), set())


def test_match_ignores_detections_inside_dontcare_by_area_share():
    dontcare = label("DontCare", bbox=(0, 0, 100, 100))
    inside = pred(box=(10, 10, 20, 20))       # IoU 0.01, but all of it inside
    half = pred(box=(95, 10, 105, 20))        # 50% inside
    outside = pred(box=(96, 10, 106, 20))     # 40% inside
    m = ev.match_frame([inside, half, outside], [dontcare])
    assert as_sets(m) == (set(), {2}, {0, 1}, set())


def test_match_comes_before_dontcare():
    labels = [label("DontCare", bbox=(0, 0, 100, 100)), label("Car", bbox=(10, 10, 20, 20))]
    m = ev.match_frame([pred(box=(10, 10, 20, 20))], labels)
    assert as_sets(m) == ({(0, 1)}, set(), set(), set())


def test_match_empty_inputs():
    labels = [label("Car"), label("Pedestrian", bbox=(20, 0, 30, 10)), label("Van"),
              label("DontCare", bbox=(50, 0, 60, 10))]
    m = ev.match_frame([], labels)
    assert as_sets(m) == (set(), set(), set(), {0, 1})
    m = ev.match_frame([pred("Car"), pred("Pedestrian")], [])
    assert as_sets(m) == (set(), {0, 1}, set(), set())


def test_match_ignores_whether_a_prediction_has_depth():
    m = ev.match_frame([pred(position=None), pred(box=(20, 0, 30, 10), position=(0, 0, 10))],
                       [label(), label(bbox=(20, 0, 30, 10))])
    assert set(m.pairs) == {(0, 0), (1, 1)}


# --------------------------------------------------------------------------
# gt_center_cam2
# --------------------------------------------------------------------------

def test_gt_center_is_half_the_height_above_the_bottom():
    lab = label(location=(1.0, 2.0, 10.0), h=1.5)
    assert ev.gt_center_cam2(lab, np.zeros(3)) == pytest.approx([1.0, 1.25, 10.0])


def test_gt_center_adds_the_camera_02_offset():
    lab = label(location=(1.0, 2.0, 10.0), h=1.5)
    offset = np.array([0.06, -0.001, 0.003])
    assert ev.gt_center_cam2(lab, offset) == pytest.approx([1.06, 1.249, 10.003])


# --------------------------------------------------------------------------
# localization_errors
# --------------------------------------------------------------------------

def check_errors(e, position, range_, lateral):
    assert (e.position, e.range, e.lateral) == pytest.approx((position, range_, lateral), abs=1e-9)


def test_errors_zero_for_a_perfect_prediction():
    g = np.array([2.0, 1.0, 15.0])
    check_errors(ev.localization_errors(g.copy(), g), 0.0, 0.0, 0.0)


def test_errors_nearer_along_the_line_of_sight():
    check_errors(ev.localization_errors(np.array([0, 0, 9.0]), np.array([0, 0, 10.0])),
                 1.0, -1.0, 0.0)


def test_errors_farther_along_an_oblique_line_of_sight():
    g = np.array([3.0, 0.0, 4.0])   # |g| = 5
    check_errors(ev.localization_errors(1.2 * g, g), 1.0, 1.0, 0.0)


def test_errors_sideways():
    check_errors(ev.localization_errors(np.array([1, 0, 10.0]), np.array([0, 0, 10.0])),
                 1.0, math.sqrt(101) - 10, 1.0)


def test_errors_mixed():
    # p - g = (1, 0, -2): 2 m nearer along the line of sight, 1 m across it.
    check_errors(ev.localization_errors(np.array([1, 0, 8.0]), np.array([0, 0, 10.0])),
                 math.sqrt(5), math.sqrt(65) - 10, 1.0)


# --------------------------------------------------------------------------
# ray_box_entry
# --------------------------------------------------------------------------

def devkit_entry(direction, center, size_lhw, rotation_y, t_max=40.0, step=1e-4):
    """Reference entry distance by marching along the ray, with the box built
    from its 8 corners the way KITTI's devkit does (compute_box_3d)."""
    l, h, w = size_lhw
    c, s = math.cos(rotation_y), math.sin(rotation_y)
    R = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    x = [l / 2, l / 2, -l / 2, -l / 2, l / 2, l / 2, -l / 2, -l / 2]
    y = [h / 2] * 4 + [-h / 2] * 4
    z = [w / 2, -w / 2, -w / 2, w / 2, w / 2, -w / 2, -w / 2, w / 2]
    corners = (R @ np.array([x, y, z])).T + center
    # Box axes from the corners: 0-3 differ in x, 0-4 in y, 0-1 in z.
    axes = [corners[0] - corners[3], corners[0] - corners[4], corners[0] - corners[1]]
    d = np.asarray(direction, float) / np.linalg.norm(direction)
    t = np.arange(0.0, t_max, step)
    rel = t[:, None] * d - corners.mean(axis=0)
    inside = np.ones_like(t, dtype=bool)
    for a in axes:
        n = np.linalg.norm(a)
        inside &= np.abs(rel @ (a / n)) <= n / 2
    return float(t[np.argmax(inside)]) if inside.any() else None


def test_ray_box_head_on():
    # Rotation 0: l along camera x, w along z, so the near face is at z = 10 - w/2.
    assert ev.ray_box_entry(np.array([0, 0, 1.0]), np.array([0, 0, 10.0]), (4.0, 1.5, 2.0), 0.0) \
        == pytest.approx(9.0)


def test_ray_box_direction_length_does_not_matter():
    assert ev.ray_box_entry(np.array([0, 0, 5.0]), np.array([0, 0, 10.0]), (4.0, 1.5, 2.0), 0.0) \
        == pytest.approx(9.0)


def test_ray_box_turned_90_degrees():
    # Now the length runs along z: near face at z = 10 - l/2.
    assert ev.ray_box_entry(np.array([0, 0, 1.0]), np.array([0, 0, 10.0]), (4.0, 1.5, 2.0),
                            math.pi / 2) == pytest.approx(8.0)


def test_ray_box_miss_with_the_ray_parallel_to_a_face():
    # Box spans x 3..7; the ray stays at x = 0.
    assert ev.ray_box_entry(np.array([0, 0, 1.0]), np.array([5, 0, 10.0]), (4.0, 1.5, 2.0),
                            0.0) is None


@pytest.mark.parametrize("direction, center, size", [
    # The camera (y = 0) is level with the box (y -0.5..1.0), but the ray drops
    # 0.5 m per meter forward and passes under it.
    ((0, 0.5, 1.0), (0, 0.25, 10.0), (4.0, 1.5, 2.0)),
    # The box is straight ahead (camera x inside -0.4..0.4); the ray passes beside it.
    ((0.3, 0, 1.0), (0, 0.8, 10.0), (0.8, 1.75, 0.6)),
])
def test_ray_box_miss_through_a_slab_the_camera_is_in(direction, center, size):
    # Starting inside a slab doesn't mean the ray stays in it: unless the ray
    # is parallel to that slab, it still limits where the ray can be in the box.
    assert ev.ray_box_entry(np.array(direction), np.array(center), size, 0.0) is None


def test_ray_box_behind_the_camera():
    assert ev.ray_box_entry(np.array([0, 0, 1.0]), np.array([0, 0, -10.0]), (4.0, 1.5, 2.0),
                            0.0) is None


@pytest.mark.parametrize("rotation_y", [0.5, -0.5, 2.0])
def test_ray_box_oblique_matches_the_devkit_box(rotation_y):
    direction = np.array([0.08, 0.04, 1.0])
    center = np.array([0.5, 0.3, 10.0])
    size = (6.0, 1.5, 0.8)
    expected = devkit_entry(direction, center, size, rotation_y)
    assert expected is not None
    assert ev.ray_box_entry(direction, center, size, rotation_y) == pytest.approx(expected, abs=1e-3)


def test_ray_box_rotation_sign_matters():
    direction, center, size = np.array([0.1, 0, 1.0]), np.array([0, 0, 10.0]), (6.0, 1.5, 0.4)
    plus = ev.ray_box_entry(direction, center, size, 0.5)
    minus = ev.ray_box_entry(direction, center, size, -0.5)
    # +0.5 turns the box's +x end toward the camera (smaller z), so a ray to
    # the right of center enters it sooner.
    assert plus < minus


# --------------------------------------------------------------------------
# summarize, range_bin
# --------------------------------------------------------------------------

def test_summarize_empty_is_nan():
    s = ev.summarize([])
    assert s.count == 0
    assert all(math.isnan(v) for v in (s.median, s.median_abs, s.p90_abs))


def test_summarize_signed_and_absolute():
    # The median of the absolute values (2) isn't the absolute median (1).
    s = ev.summarize([-5.0, 1.0, 2.0])
    assert (s.count, s.median, s.median_abs, s.p90_abs) == (3, 1.0, 2.0, 5.0)


def test_summarize_nearest_rank_rounds_half_up():
    # Index floor(0.5 * 1 + 0.5) = 1. Python's round(0.5) would give index 0.
    assert ev.summarize([1.0, 2.0]).median == 2.0


def test_summarize_p90():
    # Index floor(0.9 * 9 + 0.5) = 8.
    assert ev.summarize([float(v) for v in range(1, 11)]).p90_abs == 9.0


def test_summarize_input_order_does_not_matter():
    assert ev.summarize([3.0, -1.0, 2.0]).median == 2.0


@pytest.mark.parametrize("r, expected", [(0.0, 0), (9.99, 0), (10.0, 1), (19.99, 1), (20.0, 2),
                                         (39.99, 2), (40.0, 3), (120.0, 3)])
def test_range_bin_edges(r, expected):
    assert ev.range_bin(r) == expected


# --------------------------------------------------------------------------
# Reading (mine): labels with DontCare, recordings
# --------------------------------------------------------------------------

LABELS = """\
0 0 Car 0 0 -1.79 296.7 161.7 455.2 292.0 2.00 1.82 4.43 -4.55 1.80 13.75 -2.11
0 -1 DontCare -1 -1 -10 100.0 150.0 200.0 200.0 -1 -1 -1 -1000 -1000 -1000 -10
"""


def test_load_labels_keeps_dontcare(tmp_path):
    path = tmp_path / "0000.txt"
    path.write_text(LABELS)
    assert [lab.type for lab in ev.load_labels(path)[0]] == ["Car", "DontCare"]
    assert [lab.type for lab in k2b.parse_labels(path)[0]] == ["Car"]


def write_recording(path, frames_2d, frames_3d, start_s=k2b.DEFAULT_START_TIME_S):
    """frames_2d: {frame: [(cls, score, (cx, cy, w, h))]};
    frames_3d: {frame: [(id, (x, y, z))]}."""
    ts = k2b.make_typestore()
    t, b = ts.types, k2b.Builder(ts)
    origin = t["geometry_msgs/msg/Pose"](
        position=t["geometry_msgs/msg/Point"](x=0.0, y=0.0, z=0.0),
        orientation=t["geometry_msgs/msg/Quaternion"](x=0.0, y=0.0, z=0.0, w=1.0))

    def hyp(cls, score):
        return t["vision_msgs/msg/ObjectHypothesisWithPose"](
            hypothesis=t["vision_msgs/msg/ObjectHypothesis"](class_id=cls, score=score),
            pose=t["geometry_msgs/msg/PoseWithCovariance"](pose=origin, covariance=np.zeros(36)))

    with Writer(path, version=9, storage_plugin=StoragePlugin.MCAP) as w:
        c2 = w.add_connection(ev.TOPIC_DETECTIONS, "vision_msgs/msg/Detection2DArray", typestore=ts)
        c3 = w.add_connection(ev.TOPIC_DETECTIONS_3D, "vision_msgs/msg/Detection3DArray",
                              typestore=ts)
        for frame, dets in frames_2d.items():
            stamp = start_s * 1_000_000_000 + frame * k2b.FRAME_PERIOD_NS
            header = b.header(stamp, k2b.CAM_FRAME)
            msg = t["vision_msgs/msg/Detection2DArray"](header=header, detections=[
                t["vision_msgs/msg/Detection2D"](
                    header=header, results=[hyp(cls, score)], id="",
                    bbox=t["vision_msgs/msg/BoundingBox2D"](
                        center=t["vision_msgs/msg/Pose2D"](
                            position=t["vision_msgs/msg/Point2D"](x=cx, y=cy), theta=0.0),
                        size_x=bw, size_y=bh))
                for cls, score, (cx, cy, bw, bh) in dets])
            w.write(c2, stamp, ts.serialize_cdr(msg, c2.msgtype))
        for frame, dets in frames_3d.items():
            stamp = start_s * 1_000_000_000 + frame * k2b.FRAME_PERIOD_NS
            header = b.header(stamp, k2b.CAM_FRAME)
            msg = t["vision_msgs/msg/Detection3DArray"](header=header, detections=[
                t["vision_msgs/msg/Detection3D"](
                    header=header, results=[hyp("Car", 0.9)], id=det_id,
                    bbox=t["vision_msgs/msg/BoundingBox3D"](
                        center=t["geometry_msgs/msg/Pose"](
                            position=t["geometry_msgs/msg/Point"](x=x, y=y, z=z),
                            orientation=origin.orientation),
                        size=b.vec3((1.0, 1.0, 1.0))))
                for det_id, (x, y, z) in dets])
            w.write(c3, stamp, ts.serialize_cdr(msg, c3.msgtype))


def test_read_recording_links_3d_to_2d_by_id(tmp_path):
    rec_path = tmp_path / "kitti_0000"
    write_recording(rec_path,
                    {0: [("Car", 0.8, (100, 50, 40, 20)), ("Pedestrian", 0.6, (300, 60, 10, 30))],
                     1: [("Car", 0.7, (100, 50, 40, 20))]},
                    {0: [("1", (2.0, 1.0, 12.0))]})
    rec = ev.read_recording(rec_path)
    assert sorted(rec.frames) == [0]
    assert rec.unfused_frames == [1]
    car, ped = rec.frames[0]
    assert (car.cls, car.score, car.box, car.position) == ("Car", pytest.approx(0.8),
                                                           (80, 40, 120, 60), None)
    assert (ped.cls, ped.box) == ("Pedestrian", (295, 45, 305, 75))
    assert ped.position == pytest.approx([2.0, 1.0, 12.0])


def test_read_recording_needs_ids(tmp_path):
    rec_path = tmp_path / "kitti_0000"
    write_recording(rec_path, {0: [("Car", 0.8, (100, 50, 40, 20))]}, {0: [("", (0, 0, 10))]})
    with pytest.raises(ValueError, match="index of its 2D detection"):
        ev.read_recording(rec_path)


def test_frame_of_rejects_stamps_off_the_grid():
    class Stamp:
        sec, nanosec = k2b.DEFAULT_START_TIME_S, 50_000_000
    with pytest.raises(ValueError, match="10 Hz grid"):
        ev.frame_of(Stamp, k2b.DEFAULT_START_TIME_S)


# --------------------------------------------------------------------------
# evaluate + report, end to end (uses your functions, so red until they're in)
# --------------------------------------------------------------------------

def test_evaluate_end_to_end():
    car = label("Car", bbox=(100, 100, 200, 200), location=(1.0, 1.5, 20.0), h=1.5, w=1.6, l=4.0)
    labels = {0: [car,
                  label("Pedestrian", bbox=(300, 100, 340, 200), location=(-2.0, 1.6, 15.0), h=1.7),
                  label("Van", bbox=(500, 100, 600, 200)),
                  label("DontCare", bbox=(700, 100, 800, 200))]}
    p = np.array([1.0, 0.75, 19.0])                    # 1 m nearer than the car's center
    recording = ev.Recording({0: [pred("Car", (100, 100, 200, 200), p),
                                  pred("Car", (500, 100, 600, 200)),           # on the Van
                                  pred("Pedestrian", (900, 100, 950, 200)),    # nothing there
                                  pred("Car", (705, 105, 795, 195))]},         # in DontCare
                             unfused_frames=[])
    result = ev.evaluate("0000", recording, labels, np.zeros(3))

    assert len(result.matched) == 1 and len(result.missed) == 1
    row = result.matched[0]
    g = np.array([1.0, 0.75, 20.0])
    assert row.gt_range == pytest.approx(np.linalg.norm(g))
    assert row.errors.range == pytest.approx(np.linalg.norm(p) - np.linalg.norm(g))
    # p's line of sight enters the box at its near face, z = 20 - w/2 = 19.2.
    assert row.surface_error == pytest.approx(np.linalg.norm(p) * (1 - 19.2 / 19.0))
    assert result.missed[0].cls == "Pedestrian"
    assert (result.false_positives, result.ignored) == ({"Pedestrian": 1}, {"Car": 2})

    report = ev.format_report([result])
    assert "| Car | 1 | 1 | 0 | 0 | 0 | 2 |" in report
    assert "| Pedestrian | 1 | 0 | 1 | 0 | 1 | 0 |" in report
