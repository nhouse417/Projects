# Camera–LiDAR Fusion on KITTI

[![CI](https://github.com/nhouse417/Projects/actions/workflows/camera_lidar_fusion.yml/badge.svg?branch=main)](https://github.com/nhouse417/Projects/actions/workflows/camera_lidar_fusion.yml)

A C++ ROS 2 (Jazzy) pipeline that detects objects in the KITTI left color camera, uses the Velodyne LiDAR to estimate each object's 3D position, and evaluates the result against KITTI ground truth. Runs on macOS and Linux with RoboStack + pixi. RViz2 is the visualizer; there's no Gazebo.

![RViz2 during sequence 0000: the camera image with 2D detections above, the LiDAR scan with KITTI's 3D boxes and the fused 3D positions below](docs/fusion_0000.webp)

*Sequence 0000 in RViz2 at its real 10 Hz. Top: the camera image with the detector's boxes (green Car, red Pedestrian). Bottom: the LiDAR scan, KITTI's labeled 3D boxes (wireframes), and the fusion node's 3D position for each detection (spheres, same colors). Data from the [KITTI Vision Benchmark Suite](https://www.cvlibs.net/datasets/kitti/), CC BY-NC-SA 3.0.*

**Status:** complete and verified on real KITTI data: a KITTI → rosbag2 converter, a 2D detector (YOLO11n on ONNX Runtime C++, its pre- and post-processing checked against Ultralytics), the LiDAR → image projection, a 3D position for each detection from the LiDAR points inside its box, and an evaluation against KITTI's labels. GitHub Actions checks the formatting, builds, and runs the C++ and Python tests on Linux for every change.

## Results

KITTI tracking sequences 0000, 0011 and 0016 (736 frames, every one fused), default parameters, scored against KITTI's labels with `pixi run eval`. Errors are medians over the detections matched to a label, measured against the center of the label's 3D box; "within 20 m" goes by the label's distance from the camera.

| | Car, within 20 m | Car, all | Pedestrian, within 20 m | Pedestrian, all |
|---|---|---|---|---|
| Labeled objects | 1,046 | 4,484 | 1,445 | 2,250 |
| Detected (2D IoU ≥ 0.5) ¹ | 89% | 68% | 71% | 71% |
| Detections given a 3D position | 100% | 98% | 100% | 100% |
| Position error, median / p90 | 1.60 / 1.83 m | 1.63 / 2.16 m | 0.12 / 0.89 m | 0.11 / 0.63 m |
| Range error (negative: nearer) ² | −1.54 m | −1.58 m | −0.01 m | +0.01 m |
| Range error vs the box's near face ² | +0.34 m | +0.27 m | +0.57 m | +0.55 m |
| Lateral error | 0.21 m | 0.18 m | 0.08 m | 0.08 m |

On an Apple M4, the detector takes ~23 ms per frame on the CPU (~17 ms with Core ML) and the fusion node ~1 ms, so the pipeline keeps up with the bags' 10 Hz.

1. Most missed labels aren't missed objects. KITTI's 2D box covers the whole object, hidden parts included, while YOLO boxes only what it sees, so a partly occluded car often overlaps its label at IoU 0.3–0.5. Breakdown in the A4 note.
2. The LiDAR only sees the side of a car facing the sensor, so the estimate lands ~1.5 m in front of the box center (the near-surface bias); measured from where the line of sight enters the labeled box, it's ~0.3 m behind that face. A pedestrian is thin, so the estimate lands on the label center; KITTI's fixed-size pedestrian box is deeper than the person, which puts its near face ~0.5 m in front of it.

## Architecture

```mermaid
flowchart TD
  bag[("ros2 bag play<br/>KITTI sequence at 10 Hz")]
  det["detector_node (C++)<br/>letterbox → YOLO11n on ONNX Runtime → decode → NMS"]
  fus["fusion_node (C++)<br/>exact-time sync → project the scan → depth in the shrunk box → back-project"]
  proj["projection_node (C++)<br/>LiDAR points on the image, colored by depth"]
  rviz["RViz2"]
  rec[("ros2 bag record")]
  ev["eval/eval_localization.py<br/>scored against KITTI's labels"]

  bag -- "/kitti/camera/image_raw" --> det
  bag -- "/kitti/camera/camera_info<br/>/kitti/velodyne/points<br/>/tf_static" --> fus
  bag -. "image, camera_info, points" .-> proj
  bag -- "points, /kitti/gt/objects" --> rviz
  det -- "/detector/detections<br/>Detection2DArray" --> fus
  det -- "/detector/image_annotated" --> rviz
  fus -- "/fusion/markers" --> rviz
  proj -. "/projection/overlay" .-> rviz
  det -- "/detector/detections" --> rec
  fus -- "/fusion/detections_3d<br/>Detection3DArray" --> rec
  rec --> ev
```

- **[Detector node](#detector-node):** turns each camera image into 2D boxes for cars and pedestrians, ~23 ms per frame.
- **[Fusion node](#3d-detections):** pairs each frame's boxes with its camera calibration and LiDAR scan by exact timestamp. It moves the scan into the camera frame with tf2 (`velodyne → camera_rect → camera_02`, from `/tf_static`) and projects it with K. Then, for each box, it takes the median depth of the points inside the box shrunk to 80%, and back-projects the box center at that depth. ~1 ms per frame.
- **[Projection node](#projection-overlay)** (dashed): the debug view used to check the calibration before building the fusion node.
- **[Evaluation](#evaluation):** `eval.launch.py` runs the two nodes without RViz2 and records their output; the evaluation script scores it offline.

## Setup

```bash
pixi install          # ROS 2 Jazzy, OpenCV, Eigen, ONNX Runtime, rosbags
pixi run build        # colcon build of src/ (Ninja, Release)
pixi run test         # build, then the C++ tests (gtest)
pixi run test-tools   # Python tests for tools/ and eval/
pixi run format       # clang-format every C++ file in src/
pixi run format-check # fail if any C++ file isn't formatted (what CI runs)
pixi run eval 0000    # score a recorded run against KITTI's labels (see Evaluation)
```

- **Running the built packages:** `pixi run ws <command>` sources `install/setup.bash` first, e.g. `pixi run ws ros2 launch kitti_bringup kitti.launch.py bag:=bags/kitti_0000`.
- **Fast DDS profile:** every process started through pixi loads `config/fastdds.xml` (shared memory only, with room for the 1.4 MB images and 1.9 MB scans; see the A3 transport note). Run `ros2` command-line tools through pixi too (`pixi run ws ros2 topic hz ...`), or they won't see the nodes.
- **Editor IntelliSense:** `pixi run build` also writes `build/compile_commands.json`. clangd finds it on its own; for VS Code's C/C++ extension, set `"C_Cpp.default.compileCommands": "${workspaceFolder}/build/compile_commands.json"`.
- **Formatting:** `.clang-format` is Google style with a 100-column limit (ROS 2's C++ style is based on Google's). To format on save in VS Code, point `"C_Cpp.clang_format_path"` at `.pixi/envs/default/bin/clang-format` and turn on `editor.formatOnSave` for C++.
- **gtest:** the C++ tests link conda-forge's gtest rather than using `ament_add_gtest()`. The conda compiler puts `$CONDA_PREFIX/include` ahead of every `-isystem`, so `gtest_vendor`'s 1.14 sources would compile against conda-forge's 1.18 headers and fail.

## Data: KITTI tracking

Download from the [KITTI tracking benchmark](https://www.cvlibs.net/datasets/kitti/eval_tracking.php). You need a free account. Get these four archives:

| Archive | Size |
|---|---|
| left color images (`data_tracking_image_2.zip`) | ~15 GB |
| Velodyne point clouds (`data_tracking_velodyne.zip`) | ~35 GB |
| camera calibration (`data_tracking_calib.zip`) | tiny |
| training labels (`data_tracking_label_2.zip`) | tiny |

Only training sequences have labels, and five of them are used. They were picked to cover both evaluated classes (counts are labeled objects summed over frames):

| Sequence | Frames | Car | Pedestrian | Notes |
|---|---|---|---|---|
| 0000 | 154 | 243 | 22 | short urban street, cyclist ahead |
| 0001 | 447 | 2,681 | 112 | no LiDAR scan for frames 177–180 |
| 0005 | 297 | 1,275 | 0 | |
| 0011 | 373 | 3,405 | 201 | |
| 0016 | 209 | 836 | 2,027 | pedestrian-heavy |
| **Total** | **1,480** | **8,440** | **2,362** | |

To compare other sequences, count the classes in their label files:

```bash
awk '{print $3}' data/kitti_tracking/training/label_02/0016.txt | sort | uniq -c
```

The archives are large, so extract only the sequences you need:

```bash
mkdir -p data/kitti_tracking && cd data/kitti_tracking
unzip ~/Downloads/data_tracking_calib.zip
unzip ~/Downloads/data_tracking_label_2.zip
for s in 0000 0001 0005 0011 0016; do
  unzip ~/Downloads/data_tracking_image_2.zip "training/image_02/$s/*"
  unzip ~/Downloads/data_tracking_velodyne.zip "training/velodyne/$s/*"
done
```

Expected layout:

```
data/kitti_tracking/training/
├── image_02/0000/000000.png …
├── velodyne/0000/000000.bin …
├── calib/0000.txt
└── label_02/0000.txt
```

`data/` and `bags/` are gitignored.

### Keeping the data on an external drive

The velodyne zip alone is ~35 GB, so the zips, extracted sequences and bags can all live on a USB drive.

- **Format:** exFAT or APFS. FAT32 can't hold files over 4 GB. On exFAT, macOS writes hidden `._*` files next to real ones; the converter ignores them.
- **Slow downloads:** KITTI's server limits each connection, so a browser download can take many hours. A multi-connection download is worth trying:
  ```bash
  pixi exec -s aria2 aria2c -x 16 -s 16 --file-allocation=none "<download link>"
  ```
- **Check a zip is complete** before extracting (it reads only the index at the end of the file):
  ```bash
  unzip -l "/Volumes/<drive>/data_tracking_velodyne.zip" | tail -1
  ```
- **Point the tools at the drive.** Run `pixi` from this folder, and quote paths that contain spaces:
  ```bash
  pixi run kitti-to-bag 0000 0001 0005 0011 0016 --kitti-root "/Volumes/<drive>/kitti_tracking" --out-dir "/Volumes/<drive>/bags"
  pixi run play "/Volumes/<drive>/bags/kitti_0000"
  ```

## KITTI → rosbag2

```bash
pixi run kitti-to-bag 0000 0001 0005 0011 0016   # writes bags/kitti_<seq>/ (MCAP)
pixi run kitti-to-bag 0000 --max-frames 50  # quick subset
```

Each frame k is stamped `1600000000 s + k·0.1 s`, and every topic in a frame has the same stamp.

| Topic | Type | frame_id |
|---|---|---|
| `/kitti/camera/image_raw` | `sensor_msgs/Image` (bgr8) | `camera_02` |
| `/kitti/camera/camera_info` | `sensor_msgs/CameraInfo` | `camera_02` |
| `/kitti/velodyne/points` | `sensor_msgs/PointCloud2` (x, y, z, intensity) | `velodyne` |
| `/kitti/gt/objects` | `vision_msgs/Detection3DArray` | `camera_rect` |
| `/tf_static` | `velodyne → camera_rect → camera_02` | |

`camera_rect` is KITTI's rectified camera-0 frame (`R0_rect · Tr_velo_cam`), where the labels live. `camera_02` adds P2's ~6 cm offset, so `camera_info.p` is `[K | 0]`. Projecting through TF to `camera_02` and then K gives the same pixel as KITTI's `P2 · R0_rect · Tr_velo_cam`. A unit test checks this.

### View it

```bash
pixi run rviz                       # terminal 1
pixi run play bags/kitti_0000       # terminal 2
```

RViz2 shows the camera image, the point cloud colored by intensity, the TF frames, and the GT boxes.

After `pixi run build`, one command does both (`rviz:=false` for playback only):

```bash
pixi run ws ros2 launch kitti_bringup kitti.launch.py bag:=bags/kitti_0000
```

## Detector model: YOLO11n → ONNX

The detector runs YOLO11n (COCO classes) through ONNX Runtime. Export it once in the separate `export` environment, which has Ultralytics and PyTorch but no ROS. It's macOS-only, and CI doesn't need it.

```bash
pixi run export-yolo     # first run downloads yolo11n.pt; writes models/yolo11n_384x1280.onnx
```

- **Input:** a static 1280×384 (W×H). Both sides divide by the largest stride (32), the shape is close to KITTI's 3.3:1, and the scale is about 1 for both KITTI image sizes (1242×375 and 1224×370), so there's no top/bottom padding. The node reads the size from the model, so another size is just a re-export (`--imgsz H W`).
- **Output:** raw candidates `[1, 84, 10080]` (box center and size, then 80 class scores). The node does the decode and NMS itself.
- **License:** Ultralytics code and the YOLO11 weights are AGPL-3.0. They're used here for a personal project, and neither is committed (`models/` is gitignored).

### Reference check against Ultralytics

`test_reference` runs the C++ pipeline on frame 0 of sequences 0000 and 0016 and compares the boxes with Ultralytics' own predict, within 1 px. The boxes are committed in `src/detector_cpp/test/data/`. KITTI's frames aren't in the repo, so the test reads them from `data/kitti_tracking/` (or `KITTI_ROOT`) and skips when the model or the frames are missing (as in CI):

```bash
pixi run yolo-reference   # writes the fixtures; --kitti-root to read frames from elsewhere
pixi run test             # or KITTI_ROOT="/Volumes/<drive>/kitti_tracking" pixi run test
```

Both frames match, which covers both KITTI image sizes (padding 4 and 5 px left/right). Preprocessing (scale, padding, RGB order, /255, planar layout) and decoding therefore agree with what the model was trained on. On macOS each frame also runs through Core ML and matches within the same 1 px.

## Detector node

`detector_node` runs the pipeline on every camera frame and publishes:

| Topic | Type | Content |
|---|---|---|
| `/detector/detections` | `vision_msgs/Detection2DArray` | `Car` / `Pedestrian` with score, box center and size in image pixels |
| `/detector/image_annotated` | `sensor_msgs/Image` (bgr8) | the frame with boxes drawn: cars green, pedestrians red |

Both copy the image header, so A3 can pair detections with the LiDAR scan by exact timestamp. Frames with no boxes still get an empty array. Parameters: `model_path`, `conf_threshold` (0.25), `iou_threshold` (0.5), `use_coreml` (false; macOS only, add `--ros-args -p use_coreml:=true`). Every 2 s the node logs the mean and p95 of each stage (preprocess, inference, postprocess) and the number of frames processed so far.

```bash
pixi run ws ros2 launch kitti_bringup detector.launch.py bag:=bags/kitti_0000
pixi run ws ros2 launch kitti_bringup detector.launch.py bag:=bags/kitti_0016 use_coreml:=true
```

`detector.launch.py` starts the node and includes `kitti.launch.py` for playback and RViz2. RViz2 shows the annotated image in its Detections panel, next to the point cloud and the GT boxes. `rviz:=false` plays without RViz2, and `delay:=<seconds>` changes the wait before playback (2 s). To run the pieces by hand instead:

```bash
pixi run ws ros2 run detector_cpp detector_node              # terminal 1
pixi run play bags/kitti_0000                                # terminal 2
pixi run ws ros2 run rqt_image_view rqt_image_view           # terminal 3: pick /detector/image_annotated
```

## Projection overlay

`projection_node` (package `fusion_cpp`) checks the calibration chain by drawing every LiDAR point that lands in the camera image onto that image. It publishes `/projection/overlay` (`sensor_msgs/Image`, bgr8) with the camera image's header.

- **Inputs:** the image, its `camera_info` and the Velodyne scan, paired by exact timestamp (`message_filters::TimeSynchronizer`). A frame missing any of the three is skipped, as are 0001's frames without a scan.
- **Geometry:** the LiDAR → camera transform comes from TF (`camera_02` ← `velodyne`), and the intrinsics K come from `camera_info`. `project_points` moves each point into the camera frame, keeps it only if it's in front of the camera (z > 0), projects it with K, and keeps it only if it lands inside the image. It's a plain C++/Eigen function with 10 gtests: the pinhole formula, image edges, points behind the camera, the direction of the transform, and agreement with KITTI's own `P2 · R0_rect · Tr_velo_cam` chain on real calibration.
- **Colors:** each point is a dot colored by its depth (camera z) on OpenCV's TURBO scale, from blue (near) to red at `max_depth` (50 m) and beyond.

```bash
pixi run ws ros2 launch kitti_bringup projection.launch.py bag:=bags/kitti_0000
pixi run ws ros2 launch kitti_bringup projection.launch.py bag:=bags/kitti_0016 max_depth:=30.0
```

`projection.launch.py` includes `kitti.launch.py`, so `rviz:=false` and `delay:=<seconds>` work as with the detector. RViz2 shows the overlay in its Projection panel. By hand: `pixi run ws ros2 run fusion_cpp projection_node`, then `pixi run play bags/kitti_0000 --wait-for-all-acked 2000`.

## 3D detections

`fusion_node` (package `fusion_cpp`) gives each 2D detection a 3D position from the LiDAR points that land inside its box. It publishes:

| Topic | Type | Content |
|---|---|---|
| `/fusion/detections_3d` | `vision_msgs/Detection3DArray` | one detection per 2D box with enough LiDAR points: the class and score of the 2D detection, a position in the `camera_02` frame (x right, y down, z forward), and as `id` the index of the 2D detection in the same frame's `/detector/detections` |
| `/fusion/markers` | `visualization_msgs/MarkerArray` | a 0.5 m sphere per detection, green for cars and red for pedestrians, with one marker namespace per class |

Both copy the header of the detections, so they carry the image's timestamp.

- **Inputs:** the detector's `/detector/detections`, `camera_info` and the scan, paired by exact timestamp. The node doesn't need the image itself, which keeps 1.4 MB per frame off it.
- **Depth per box:** the scan is projected into the image with `project_points`, as in the overlay. Each box is shrunk about its center to `box_shrink` (0.8) of its width and height, which leaves out the background points just inside its edges. The depth is the `depth_percentile` (0.5, the median) of the depths of the points in the shrunk box. A few stray points from the background or a closer object barely move the median, but they would pull a mean. A box with fewer than `min_points` (5) points gets no 3D detection and is counted in `boxes_no_depth`.
- **Position:** the box center is back-projected at that depth: X = (u − cx)·Z/fx, Y = (v − cy)·Z/fy, Z = depth. The 3D box size is the 2D box's width and height at that depth, with the length set to the width because a single camera view can't measure it. Only the position is meant to be used.
- **Library:** `shrink_box`, `depths_in_box` and `robust_depth` (`box_depth.hpp`) and `back_project` (`projection.hpp`) are plain C++/Eigen functions with 17 gtests:
  - shrinking about the box center
  - the half-open box edges
  - the rounded percentile index
  - too few points and empty input
  - a median that ignores background bleed
  - back-projection undoing `project_points`
- **Parameters** are read-only and range-checked when declared: `box_shrink` 0.1–1, `depth_percentile` 0–1, `min_points` 1–1000. An out-of-range value stops the node at startup. Every 2 s the node logs how many frames, boxes and boxes without a depth it has handled so far, and the mean and p95 of each stage (projecting the scan, the boxes, building and publishing the output) and of the whole callback.

```bash
pixi run ws ros2 launch kitti_bringup fusion.launch.py bag:=bags/kitti_0000
pixi run ws ros2 launch kitti_bringup fusion.launch.py bag:=bags/kitti_0016 depth_percentile:=0.3 box_shrink:=0.7 min_points:=10
```

`fusion.launch.py` starts the detector and the fusion node and includes `kitti.launch.py`, so `use_coreml`, `rviz:=false` and `delay:=<seconds>` work as before. In RViz2 (fixed frame `velodyne`) the spheres appear among the point cloud and the GT boxes, and the Detections panel shows the 2D boxes they came from.

## Evaluation

`eval/eval_localization.py` scores recorded runs of the pipeline against KITTI's labels.

```bash
pixi run ws ros2 launch kitti_bringup eval.launch.py seq:=0000   # records results/kitti_0000
pixi run eval 0000 0016 0011                                    # prints a Markdown report
```

- **Recording:** `eval.launch.py` starts the detector and the fusion node without RViz2, records `/detector/detections` and `/fusion/detections_3d` with `ros2 bag record`, plays `bags/kitti_<seq>`, and shuts everything down 2 s after playback ends. It takes the same parameters as `fusion.launch.py`, so a tuned run can be scored too. `ros2 bag record` won't overwrite a folder, so delete `results/kitti_<seq>` before recording a sequence again. `results/` is gitignored.
- **Labels:** `label_02/<seq>.txt` and `calib/<seq>.txt` under `data/kitti_tracking/training/` (`--kitti-root` to change it), with KITTI's DontCare regions kept.
- **2D and 3D together:** each 3D detection's `id` is the index of its 2D detection, so a box without enough LiDAR points still counts as a detection, just one without a position.
- **Matching, per frame:** a detection matches a label of the same class at 2D IoU ≥ 0.5, one to one, taking pairs in order of IoU over the whole frame. As in KITTI's own evaluation, a leftover detection is ignored if it matches a Van (for Car) or a Person_sitting (for Pedestrian), or if at least half of its area lies in a DontCare region; otherwise it's a false positive. Cyclist isn't a neighbor of Pedestrian, so a cyclist detected as a person is a false positive. Car and Pedestrian labels left over are misses.
- **Errors** of each matched position p against the label's box center g, both in `camera_02` (KITTI's `location` is the bottom center, in `camera_rect`):
  - **position:** ‖p − g‖
  - **range:** ‖p‖ − ‖g‖, negative when the prediction is nearer than the center
  - **lateral:** the length of the part of p − g across the line of sight to g
  - **range vs near surface:** ‖p‖ minus the distance along p's line of sight to where it enters the labeled 3D box (slab method). This compares the prediction with the surface the LiDAR can actually see.
- **Report:** per class, by the label's range (0–10, 10–20, 20–40, 40+ m) and by KITTI occlusion level: the median and 90th percentile of each error (nearest rank, as in the fusion node), and how many labels the detector missed or matched without a depth.
- **Tests:** 54 pytest cases, written before the code: IoU edges, greedy matching over the whole frame, neighbor classes and DontCare by area share, the three error components, ray–box entry checked against a box built from its 8 corners the way KITTI's devkit does, nearest-rank percentiles, range bins, reading recordings, and one end-to-end case.

## Tests and CI

| Suite | Covers | Cases |
|---|---|---|
| `detector_cpp/test_yolo` (gtest) | letterbox, unletterbox, decode, IoU, NMS | 24 |
| `detector_cpp/test_latency_stats` | mean, p95 (nearest rank), clear | 6 |
| `detector_cpp/test_reference` | the whole C++ pre/post-processing vs Ultralytics on two KITTI frames, CPU and Core ML | 4 |
| `fusion_cpp/test_projection` | LiDAR → pixel with a known K, image edges, points behind the camera, the real KITTI calibration vs P2 · R0_rect · Tr_velo_cam; back-projection | 14 |
| `fusion_cpp/test_box_depth` | box shrinking, in-box depths, robust depth incl. the empty and too-few-points cases | 13 |
| `tests/test_kitti_to_bag.py` (pytest) | the converter, on a synthetic sequence with real calibration | 12 |
| `tests/test_eval_localization.py` | the evaluation (see above) | 54 |
| `tests/test_merge_compile_commands.py` | the IntelliSense helper | 2 |

`colcon test-result` reports 66 for the C++ side: the 61 cases plus one entry per test executable.

- **Tests first:** for the core functions, the tests were written before the code and checked against deliberately broken versions (row-major output reads, a missing BGR→RGB, class-agnostic NMS, an inverted transform, range instead of depth, floor instead of nearest rank, and so on) to make sure each mistake fails a test.
- **CI:** `.github/workflows/camera_lidar_fusion.yml` at the monorepo root runs on pushes to main and on pull requests that change this folder. On `ubuntu-latest`, pixi installs the default environment from the same `pixi.lock` used on macOS (`--locked`, so a stale lockfile fails the run), then runs `pixi run format-check`, `pixi run test` (colcon build + gtest) and `pixi run test-tools` (pytest). The test steps still run after a format failure, so one push shows every problem. The environment is cached, written only by runs on main.
- **Skipped in CI:** `test_reference` needs the exported model and two KITTI frames, which aren't in the repo (the weights are AGPL-3.0, and KITTI is downloaded separately), and its Core ML half needs macOS, so all 4 cases skip there. Run it locally after `pixi run export-yolo`.

## Limitations and next steps

| Limitation | Effect, measured in the evaluation | Next step |
|---|---|---|
| **A point on the surface, not a box.** The position is the box center's line of sight at the median LiDAR depth, and the LiDAR only sees the side facing it. | Cars land a median 1.5 m nearer than the center of their labeled box. | Fit a 3D box (center, size, heading) to the in-box points, for example with L-shape fitting in bird's-eye view. |
| **One median per box.** Points from a car in front or the background behind are in the box too. | Car p90 position error of 10.2 m for largely occluded cars and 12.1 m beyond 40 m (1.9 m fully visible). | Cluster the in-box depths and take the nearest cluster with enough points, or use instance masks instead of boxes. |
| **Sparse LiDAR at range.** | 53 of 615 matched cars beyond 40 m (8.6%) have fewer than 5 points in the box and get no position; none within 40 m. | Accept fewer points with a lower confidence, or carry the position over from earlier frames with a tracker. |
| **COCO classes.** The detector is pretrained on COCO, which has no cyclist or van class. | Cyclists come back as pedestrians: 364 of the 718 pedestrian false positives. Vans come back as cars (ignored in scoring, as in KITTI's own evaluation). | Fine-tune on KITTI's Car, Van, Pedestrian and Cyclist classes. |
| **Crowds.** People walking together overlap enough that NMS keeps one box. | 295 missed pedestrians in 0016 sat under a neighbor's box. | A detector trained on crowds, or a per-class NMS threshold. |
| **Whole-object labels vs visible-part detections.** KITTI's 2D box includes hidden parts; YOLO's doesn't. | 596 cars counted as missed with a detection at IoU 0.3–0.5, 555 of them occluded. | Score with 3D metrics (KITTI's 3D AP), or match on the visible part of the label. |
| **Every frame on its own.** | No velocity, and a box without enough points has no position that frame. | Multi-object tracking (Kalman filter and Hungarian matching). |
| **Bag replay with shared timestamps.** Every topic in a KITTI frame has the same stamp. | Exact-time sync pairs every frame here. | Approximate-time sync and motion compensation of the scan for live sensors, which aren't triggered together. |

- **Scope:** 3 of KITTI tracking's 21 training sequences (736 frames), latency on an Apple M4 only, and CI runs the unit tests but not the nodes. A launch test on a small synthetic bag would cover the nodes end to end in CI.

## Notes

- **Step 0 (converter):** tested on a synthetic sequence with real KITTI calibration. Tests cover parsing, timestamps, image/cloud round-trip, GT box placement, `/tf_static` latching, and agreement with the KITTI projection chain. `ros2 bag play` runs at 10 Hz, and `tf2_echo velodyne camera_02` shows the camera 0.27 m ahead of and 7 cm below the LiDAR.
- **Step 0 on real data:** all five sequences (1,480 frames) convert with every topic's count matching the image count, except that sequence 0001 has no scan for frames 177–180 (443 clouds for 447 images). In RViz2, sequence 0000 shows the image, the cloud in the `velodyne` frame, and GT boxes sitting on the parked cars and the cyclist ahead. A numeric check on three sequences:

  | Check | 0000 Car | 0011 Car | 0016 Car | 0016 Pedestrian |
  |---|---|---|---|---|
  | GT boxes containing LiDAR points | 242 / 243 | 3,255 / 3,405 | 836 / 836 | 2,027 / 2,027 |
  | In-box points with `rotation_y` sign flipped | 71% of correct | 55% of correct | n/a | n/a |
  | In-box points that land in the image and inside the labeled 2D box (±3 px) | 100% | 100% | 100% | ~95% |

  - **Cars:** in-box points that miss the 2D box all project outside the image. They belong to cars cut off at the image edge, whose labeled 2D box stops at the border. A3 will only see the in-image part of those cars.
  - **Orientation:** the sign-flip check only works on 0000 and 0011. Every car in 0016 is parked at about ±90°, where a flipped sign gives the same box, and pedestrian boxes are nearly square (1.02 × 0.79 m on average).
  - **Pedestrians:** about 5% of in-image points land outside the labeled 2D box, by a median of 10 px (90th percentile 26 px). KITTI gives each pedestrian track one fixed-size 3D box and labels the left/right image boundaries separately, so the 3D box is looser than the 2D one. That makes background bleed a bigger risk for pedestrians in A3.
  - **Near-surface bias:** inside each box, LiDAR returns cluster on the side facing the sensor. A4 measures this offset against KITTI's box positions.
- **A1, detector library (`detector_cpp`):** letterbox, unletterbox, decode, IoU and NMS in plain C++ with OpenCV, no ROS, so gtest calls them directly. 24 unit tests were written before the code, including the cases that catch common mistakes: reading the output row-major, skipping BGR→RGB, rounding the padding, letting suppressed boxes suppress others, class-agnostic NMS, and filtering classes before picking the best one. The reference check above passes on both frames.
  - **Known issues, to be measured in A4:** on 0000 frame 0, YOLO returns the cyclist ahead as `person` (0.77), which would become a false Pedestrian, and the white van as `car` (0.83), while KITTI labels it `Van`.
- **A1, detector node:** on sequences 0000 and 0016, frame 0 gives the same 3 and 15 boxes as the reference fixtures, `/detector/detections` holds 9.9 Hz, and every frame is processed (154 and 209, none dropped). Latency per frame on an Apple M4, ONNX Runtime on the CPU:

  | Stage | Mean | p95 |
  |---|---|---|
  | Preprocess (cv_bridge + letterbox) | 0.8 ms | 0.8–1.4 ms |
  | Inference | ~21 ms | 22–26 ms |
  | Postprocess (decode + NMS + unletterbox) | 0.8 ms | 1.0 ms |

  Inference is about 93% of the ~23 ms frame, well inside the 100 ms between frames. The first 2 s window is slower (one ~70 ms preprocess frame, inference p95 30 ms) while buffers are allocated and ONNX Runtime warms up.
  - **Known issues, seen in the annotated image:** the cyclist in 0000 comes out as Pedestrian and the van as Car, as above. In 0016, a row of parked bikes gives a `Car` 0.29 false positive.
- **A1, Core ML backend (`use_coreml:=true`):** ONNX Runtime hands the whole model to Core ML as one program (all 320 nodes), and Core ML runs it on the GPU. The reference check passes on both frames, and on a test input the raw box outputs differ from the CPU's by at most 0.003 px. Both bags still run with no dropped frames (154 and 209). In the node on an Apple M4, steady state at 10 Hz:

  | Stage, mean (p95) | CPU | Core ML |
  |---|---|---|
  | Preprocess | 0.8 ms (0.8–1.4) | 3.3 ms (3.7–4.0) |
  | Inference | 21 ms (22–26) | 12.4 ms (14–17) |
  | Postprocess | 0.8 ms (1.0) | 1.3 ms (1.3–2.5) |
  | Total | ~23 ms | ~17 ms |

  - **Inference is 1.7× faster in the node, not the 3–4× a benchmark shows.** Run back to back, the same model takes 19.8 ms on the CPU and 6.0 ms with Core ML. Run once every 100 ms, as the node does, the same benchmark takes 30.0 and 12.9 ms. Between frames the hardware sits idle and macOS lowers its clock speeds (and may move the thread to an efficiency core), so each short burst of work starts on slowed-down hardware. Preprocess and postprocess slow down for the same reason: with CPU inference, ONNX Runtime keeps the cores busy for most of each frame, but with Core ML the CPU is mostly idle. The in-node numbers are the ones that count for a 10 Hz pipeline.
  - **The Neural Engine isn't used.** Limited to CPU and Neural Engine, Core ML runs no faster than on the CPU alone (15.9 ms back to back). The likely reason is that ONNX Runtime gives Core ML a 32-bit float model, while the Neural Engine computes in 16-bit.
  - **Warm-up:** the first run of a new Core ML session took 1.6 s while the model was compiled for the GPU. At 10 Hz the subscription queue (10 messages) would overflow and drop frames, so `OnnxModel` runs once on a dummy input when it loads, before the node subscribes.
- **A1, launch file and frame count:** with `detector.launch.py ... rviz:=false`, every frame is processed: 154 (0000) and 209 (0016) on the CPU, and 209 (0016) with Core ML. Every full 2 s window holds 20 frames, and `ros2 topic hz /detector/detections` averages 10.0 Hz (0.067–0.133 s between messages).
  - **Last frame:** `ros2 bag play` exits as soon as it has sent the last message, which can cut off the last 1.4 MB image before it's fully delivered (153 of 154). A longer `delay` doesn't help. The launch file plays with `--wait-for-all-acked 2000`, so the player waits up to 2 s for subscribers to confirm they have everything.
  - **With RViz2 open, a few frames are lost mid-run** (142 and 151 of 154 in two runs), and the 2 s windows swing between 12 and 27 frames. The node keeps up (its timings barely change), so the loss is in delivering large messages between processes while RViz2 renders the point cloud. The likely cause: Fast DDS's default shared-memory segment is 512 KB, so the 1.4 MB images and 1.9 MB clouds go over local UDP in fragments. Fixed in A3 with a larger shared-memory segment (see the A3 transport note below): 154 of 154 with RViz2 open.
  - **At startup,** RViz2 logs "Error transforming pose from frame 'camera_rect' to frame 'velodyne'" from the GT box display for about 3 s, then draws the boxes.
- **A2, projection overlay:** the points line up with the objects in both sequences. In 0000, the cyclist ahead, the parked car on the right and the poles on the left are covered by points that stop at their outlines. In 0016, each pedestrian crossing and each bollard is outlined by its own points. The color is nearly uniform within each object, so no background points land on it, and the road goes from blue to green as it recedes. A wrong transform or K would shift the points off the objects, more so toward the image edges.
  - **K per sequence**, as the node logs it from `camera_info`. Every sequence has its own calibration, which is why the node takes K with each frame instead of caching the first one:

    | Sequence | Image | fx = fy | cx | cy |
    |---|---|---|---|---|
    | 0000 | 1242×375 | 721.54 | 609.56 | 172.85 |
    | 0016 | 1224×370 | 707.05 | 604.08 | 180.51 |

  - **Points only cover the lower part of the image.** The HDL-64E's vertical field of view is about +2° to −24.8°, so it never sees the tree tops or upper floors.
  - **Frames are lost even without RViz2,** and not because the node falls behind. A version of the node that did no work, with temporary per-topic counters, received 208 images, 203 camera_infos and 209 scans on 0016, which paired into 202 frames. So the loss happens in delivery, before the synchronizer, and even the small `camera_info` messages are lost. Through the launch file without RViz2, 0000 gave 148 of 154. With RViz2 (whose config also subscribes to the 1.9 MB cloud), 0000 gave 151, and 0016 gave 203 with RViz2 started first and 191 with it started during playback. `/tf_static` was also delivered 2.5 s or more after playback started, so the first frames are skipped for a missing transform. This node subscribes to the image and the scan, about 3.3 MB per frame, so it hits the transport limit described under the A1 launch file even without RViz2. Fixed in A3 (see the transport note below): 209 of 209 on 0016 with RViz2 open, and no missing-transform warnings.
- **A3, 3D detections:** results with the default parameters and RViz2 open:

  | | 0000 | 0016 |
  |---|---|---|
  | Frames fused | 154 / 154 | 209 / 209 |
  | 2D boxes | 1,193 (7.7 per frame) | 2,785 (13.3 per frame) |
  | Boxes with too few LiDAR points | 89 (7.5%) | 1 (0.04%) |

  - **The spheres sit on the side of each car that faces the sensor,** not at the center of its GT box. Cars parked on the right get the sphere on their left face, and cars on the left on their right face. The LiDAR only hits the near surface, so the median depth is the near surface's depth. A4 measures this offset against KITTI's box centers.
  - **Some spheres have no GT box,** mostly far down the road. The converter drops KITTI's `DontCare` labels, which mark distant and hard-to-label objects, so these may be real objects without a label. A4 should ignore detections in `DontCare` regions, as KITTI's own evaluation does.
  - **Detector errors carry over into 3D.** The cyclist in 0000 gets a red Pedestrian sphere inside its Cyclist GT box. A `person` false positive at the image's left edge, on a parked car cut off by the border, gets that car's depth.
  - **The boxes without a depth in 0000 are distant cars.** All 89 are `Car`, with a median box of 15 × 15 px (8–33 px tall), against 55 px for the boxes that got a depth. Their centers sit on the horizon straight down the road. A 1.5 m tall car is 15 px tall at about 74 m (61–80 m for the middle half of these boxes). After the 0.8 shrink, such a box spans about 1° each way, which the HDL-64E samples with roughly 30 beams, yet fewer than 5 points come back from a car that far. None appear in the first 87 frames; they start once more of the street ahead comes into view. Their median score is 0.36 (0.66 for the boxes with a depth), so some may not be cars at all, which A4 will show. A small probe that compares `/detector/detections` with `/fusion/detections_3d` frame by frame listed these boxes.
  - **Display lag:** the markers come out of the detector and the fusion node about 30 ms after RViz2 draws the scan of the same frame, so while the car drives they trail the point cloud slightly. Before the transport fix (next note) they trailed by seconds. The messages carry the image's timestamp, so A4's matching isn't affected.
  - **Tuning:** on 0016, `depth_percentile:=0.3 box_shrink:=0.7 min_points:=10` leaves 9 boxes without a depth instead of 1, since a smaller box and a higher minimum turn more boxes away. Whether the spheres land closer to the truth can only be measured against GT, in A4, so the defaults stay until then.
- **A3, large-message transport (`config/fastdds.xml`):** every process started through pixi loads a Fast DDS profile that uses shared memory only, with a 64 MB segment per process instead of the default 512 KB, which is smaller than one image (1.4 MB) or scan (1.9 MB). Measured with `fusion.launch.py` and RViz2 open, three runs per row:

  | Fast DDS | Fused frames, 0000 (of 154) | Detector frames, 0000 | Fused frames, 0016 (of 209) | Detections behind their scan, median (max) |
  |---|---|---|---|---|
  | Default | 27, 35, 45 | 130–133 | not run | 0.7–0.8 s (1.8 s) |
  | `config/fastdds.xml` | 154, 154, 154 | 154 | 209, 209, 209 | 28–31 ms (0.28 s) |

  - **Why so few frames were fused:** the synchronizer keeps the last 10 timestamps (1 s at 10 Hz). With the default transport, a typical detection reached it 0.7 s after its scan, and many took over 1 s, by which time their scan had been dropped from the queue. With the profile, a detection arrives about 30 ms after its scan, which is the detector's own processing time. A small probe subscribed to `camera_info` (sent with the scan) and the detections measured these delays: in two extra runs for the default, and in the same runs for the profile.
  - **Without RViz2,** the default fused 136–152 of 154 frames. RViz2's subscriptions to the scan and the annotated image add about 3.3 MB per frame.
  - **The other launch files** with the profile: `detector.launch.py` processes 154 of 154 with RViz2 open, `projection.launch.py` 209 of 209 on 0016 with RViz2, and `fusion.launch.py` 209 of 209 both without RViz2 and with `use_coreml:=true`. `/tf_static` now arrives in time, so the first frames are no longer skipped for a missing transform.
  - **Fast DDS's built-in transport switches didn't help.** `FASTDDS_BUILTIN_TRANSPORTS=LARGE_DATA`, `SHM` and `UDPv4` keep the default segment size. On 0016 without RViz2 they gave 120–207 of 209 frames, within the run-to-run spread of the default (146–206).
  - **Costs:** no ROS traffic to or from other machines (everything here runs on one host). Command-line tools must also run through pixi (`pixi run ws ros2 topic hz ...`) to load the profile. A `ros2` daemon started before the change can't see the nodes, so stop it once with `pixi run ws ros2 daemon stop`. A run with RViz2 can leave its 64 MB segment behind in `/tmp/boost_interprocess`. `tools/ws_run.sh` runs `fastdds shm clean` first, which removes only segments that no running process holds.
- **A4, evaluation:** sequences 0000, 0016 and 0011 (736 frames, every one fused), default parameters, ONNX Runtime on the CPU. The tables below summarize `pixi run eval 0000 0016 0011`; the full report also breaks everything down by occlusion level.

  | Class | Labels | Matched | Missed | Matched without depth | False positives | Ignored |
  |---|---|---|---|---|---|---|
  | Car | 4,484 | 3,038 (68%) | 1,446 | 53 | 950 | 837 |
  | Pedestrian | 2,250 | 1,592 (71%) | 658 | 0 | 718 | 198 |

  Errors of the matched detections with a depth, by the label's range from the camera (medians unless noted):

  | Class, range | n | Position, median / p90 | Range | Lateral | Range vs near surface | Labels missed | Matched without depth |
  |---|---|---|---|---|---|---|---|
  | Car, 0–10 m | 272 | 1.72 / 1.92 m | −1.64 m | 0.30 m | 0.31 m | 4.6% | 0 |
  | Car, 10–20 m | 662 | 1.51 / 1.80 m | −1.37 m | 0.19 m | 0.39 m | 13.0% | 0 |
  | Car, 20–40 m | 1,489 | 1.52 / 2.08 m | −1.48 m | 0.17 m | 0.26 m | 35.5% | 0 |
  | Car, 40+ m | 562 | 1.89 / 12.09 m | −1.84 m | 0.16 m | 0.17 m | 45.6% | 53 (8.6%) |
  | Pedestrian, 0–10 m | 309 | 0.32 / 1.09 m | −0.03 m | 0.09 m | 0.48 m | 39.1% | 0 |
  | Pedestrian, 10–20 m | 723 | 0.11 / 0.27 m | −0.01 m | 0.08 m | 0.58 m | 22.9% | 0 |
  | Pedestrian, 20–40 m | 554 | 0.10 / 0.21 m | 0.03 m | 0.08 m | 0.52 m | 27.2% | 0 |
  | Pedestrian, 40+ m | 6 | 0.17 / 0.24 m | 0.01 m | 0.17 m | 0.46 m | 86.4% | 0 |

  - **Near-surface bias, cars:** every range bin puts the car a median 1.4–1.8 m nearer than the center of its labeled box, and almost all of the position error is along the line of sight (lateral 0.16–0.30 m). Measured against where the line of sight enters the labeled box instead, the prediction is only 0.17–0.39 m behind that face: the median depth spreads over the visible surface rather than its nearest point. So the LiDAR depth is accurate; the gap is the distance from the visible side to the middle of the car, which one ray and one depth can't recover. Adding half the car's expected depth along the line of sight, from its size and heading, would be the natural correction.
  - **Pedestrians land on the label center** (range median −0.03 to +0.03 m in every bin). A person is thin, so the side the LiDAR sees is close to the center. KITTI gives each pedestrian track one fixed-size box (1.02 × 0.79 m on average), deeper than the person, which is why the box's near face is ~0.5 m in front of the prediction.
  - **The long tail is occlusion and range.** The car p90 jumps to 12.1 m beyond 40 m and to 10.2 m for largely occluded cars (1.9 m fully visible): the shrunk box takes in the car in front or the background behind, and the median takes their depth.
  - **Too few LiDAR points only matters beyond 40 m.** None of the 2,423 cars matched within 40 m lacks a depth; beyond 40 m, 53 of 615 (8.6%) do. No matched pedestrian lacks one. Of A3's 89 boxes without a depth in 0000, 70 lie in DontCare regions and the other 19 are near no label.
  - **Most misses are box disagreements, not missed objects.** For each missed label, the nearest detection of the same class:

    | Missed labels | Detection at IoU ≥ 0.5, matched to a neighboring label | IoU 0.3–0.5 | IoU 0.1–0.3 | None |
    |---|---|---|---|---|
    | Car (1,446) | 195 | 596 | 269 | 386 |
    | Pedestrian (658) | 296 | 206 | 37 | 119 |

    - **KITTI's 2D box is the projection of the whole 3D box**, hidden parts included: for every car label, its width equals the projected 3D box's width (ratio 1.00). YOLO boxes only what it sees. In the 596 car pairs at IoU 0.3–0.5, the detection is a median 0.58 of the label's width at the same height, and 555 of those cars are partly or largely occluded (435 of the 596 are in 0011, which has the most cars). Each such pair counts twice, as a miss and a false positive (512 of the 950 car false positives sit on a missed car). That's also why 79% of largely occluded cars count as missed.
    - **People walking together get one box.** 295 of the 296 pedestrians whose box matched a neighbor are in 0016's groups: a second box overlapping the first by more than 0.5 is removed by NMS, or YOLO never proposes it.
    - **Truly undetected:** 386 cars (27% of car misses) and 119 pedestrians (18%, 87 of them in 0011) have no detection of their class nearby.
  - **False positives and ignored detections:** 364 of the 718 pedestrian false positives overlap a Cyclist label (the cyclist in 0000 alone gives 152), the known issue from A1. 285 car false positives are nowhere near a label. Ignored: 295 cars on Vans (the van in 0000, among others), and 542 cars and 198 pedestrians in DontCare regions.
  - **Latency per node** on an Apple M4, sequence 0000, steady-state 2 s windows from two runs (with and without RViz2), ONNX Runtime on the CPU:

    | Node, stage | Mean | p95 |
    |---|---|---|
    | Detector, preprocess | 0.8 ms | 0.9–1.1 ms |
    | Detector, inference | 21–26 ms | 23–26 ms |
    | Detector, postprocess | 0.7–0.8 ms | 1.0 ms |
    | Fusion, projecting the scan | 0.7–0.9 ms | 0.9–1.1 ms |
    | Fusion, boxes | 0.07–0.26 ms | 0.10–0.32 ms |
    | Fusion, output | 0.04–0.05 ms | 0.05–0.07 ms |
    | Fusion, whole callback | 0.8–1.1 ms | 1.1–1.3 ms |

    The fusion node is ~4% of the detector's time. Projecting the ~120,000-point scan costs the same every frame; the boxes stage grows with the number of boxes (0.08 ms at ~4 per frame, 0.26 ms at ~16), since every box scans every projected point. One detector window in the run without RViz2 reached an inference p95 of 50 ms. Both nodes time only their own callbacks, not the wait in the synchronizer for the detector's output (~30 ms, see the transport note).
- **A5, CI:** the first run on Linux passed with no code changes, although everything had been built with clang 21 on macOS until now: gcc 15.3.0 gave no warnings, the C++ tests gave 66 with 0 failures and the 4 reference cases skipped, and pytest gave 68 passed. A run without a cache takes 2 min 31 s: 38 s to install the environment, 2 s for the format check, 1 min 42 s to build and run the C++ tests, and 2 s for pytest. Each check was also confirmed to fail when it should: a misformatted file makes `pixi run format-check` exit 1, and a deliberately failing gtest makes `pixi run test` exit 1 (through `colcon test-result`). The unit tests the brief asks for in A5 (projection with a known point and calibration, robust depth with empty and few points) were written in A2 and A3, before the code they test.
