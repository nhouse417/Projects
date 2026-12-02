# Camera–LiDAR Fusion on KITTI

A C++ ROS 2 (Jazzy) pipeline that detects objects in the KITTI left color camera, uses the Velodyne LiDAR to estimate each object's 3D position, and evaluates the result against KITTI ground truth. Runs on macOS and Linux with RoboStack + pixi. RViz2 is the visualizer; there's no Gazebo.

**Status:** done and verified on real KITTI data: the environment, the KITTI → rosbag2 converter, the 2D detector (YOLO11n through ONNX Runtime C++), and the LiDAR → image projection. The detector's pre- and post-processing matches Ultralytics on real KITTI frames, and the node keeps up with the bags' 10 Hz at ~23 ms per frame on the CPU (~17 ms with Core ML). Projected LiDAR points line up with the cars, pedestrians and poles in the image. Next: depth per detection → 3D positions, evaluation, and tests + CI.

## Setup

```bash
pixi install          # ROS 2 Jazzy, OpenCV, Eigen, ONNX Runtime, rosbags
pixi run build        # colcon build of src/ (Ninja, Release)
pixi run test         # build, then the C++ tests (gtest)
pixi run test-tools   # Python tests for tools/
pixi run format       # clang-format every C++ file in src/
```

- **Running the built packages:** `pixi run ws <command>` sources `install/setup.bash` first, e.g. `pixi run ws ros2 launch kitti_bringup kitti.launch.py bag:=bags/kitti_0000`.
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

`test_reference` runs the C++ pipeline on frame 0 of sequences 0000 and 0016 and compares the boxes with Ultralytics' own predict, within 1 px. The boxes are committed in `src/detector_cpp/test/data/`. KITTI images can't be redistributed, so the test reads the frames from `data/kitti_tracking/` (or `KITTI_ROOT`) and skips when the model or the frames are missing (as in CI):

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
  - **With RViz2 open, a few frames are lost mid-run** (142 and 151 of 154 in two runs), and the 2 s windows swing between 12 and 27 frames. The node keeps up (its timings barely change), so the loss is in delivering large messages between processes while RViz2 renders the point cloud. The likely cause: Fast DDS's default shared-memory segment is 512 KB, so the 1.4 MB images and 1.9 MB clouds go over local UDP in fragments. That will be fixed in A3, where the fusion node needs every image–cloud pair. Until then the frame counts are measured without RViz2.
  - **At startup,** RViz2 logs "Error transforming pose from frame 'camera_rect' to frame 'velodyne'" from the GT box display for about 3 s, then draws the boxes.
- **A2, projection overlay:** the points line up with the objects in both sequences. In 0000, the cyclist ahead, the parked car on the right and the poles on the left are covered by points that stop at their outlines. In 0016, each pedestrian crossing and each bollard is outlined by its own points. The color is nearly uniform within each object, so no background points land on it, and the road goes from blue to green as it recedes. A wrong transform or K would shift the points off the objects, more so toward the image edges.
  - **K per sequence**, as the node logs it from `camera_info`. Every sequence has its own calibration, which is why the node takes K with each frame instead of caching the first one:

    | Sequence | Image | fx = fy | cx | cy |
    |---|---|---|---|---|
    | 0000 | 1242×375 | 721.54 | 609.56 | 172.85 |
    | 0016 | 1224×370 | 707.05 | 604.08 | 180.51 |

  - **Points only cover the lower part of the image.** The HDL-64E's vertical field of view is about +2° to −24.8°, so it never sees the tree tops or upper floors.
  - **Frames are lost even without RViz2,** and not because the node falls behind. A version of the node that did no work, with temporary per-topic counters, received 208 images, 203 camera_infos and 209 scans on 0016, which paired into 202 frames. So the loss happens in delivery, before the synchronizer, and even the small `camera_info` messages are lost. Through the launch file without RViz2, 0000 gave 148 of 154. With RViz2 (whose config also subscribes to the 1.9 MB cloud), 0000 gave 151, and 0016 gave 203 with RViz2 started first and 191 with it started during playback. `/tf_static` was also delivered 2.5 s or more after playback started, so the first frames are skipped for a missing transform. This node subscribes to the image and the scan, about 3.3 MB per frame, so it hits the transport limit described under the A1 launch file even without RViz2. The fix is the first step of A3.
