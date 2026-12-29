# Gesture-controlled robot

A hand gesture seen by a XIAO Vision AI Camera drives a simulated robot in ROS 2. Rock, paper, and scissors each trigger a distinct robot action. The camera-to-ROS link starts as a Python serial bridge (v1) and is later replaced by micro-ROS over Wi-Fi (v2), without changing anything downstream of the topic. Development runs natively on an M4 Mac.

## Status

| Phase | Work | Status |
|---|---|---|
| 1 | Firmware v1: Arduino sketch reads gestures, debounces, prints JSON over USB | Done |
| 2 | `gesture_msgs` contract and the Python serial bridge | Done |
| 3 | C++ behavior node drives turtlesim, with a safety watchdog | Done |
| 4 | Hand mimic in RViz2, then hand and TurtleBot3 in Gazebo | Done |
| 5 | Firmware v2: ESP-IDF, a custom AT client, micro-ROS over Wi-Fi | Done |
| 6 | Swap the transport, rerun the same tests, benchmark v1 against v2 | Done |

## Goals

- Rock, paper, and scissors each trigger a distinct, repeatable robot action in simulation.
- A dropped gesture, unplugged camera, or lost Wi-Fi link always stops the robot within about 2 seconds.
- The camera-to-ROS link can be swapped from the Python bridge to micro-ROS with no change to the behavior node, the simulation, or the topic.
- The project produces measurable v1 vs v2 results.

Out of scope: training a custom model, real robot hardware, and continuous hand tracking. The bounding-box center is carried in the message so tracking can be added later.

## Architecture

Both versions share the camera, the debounce code, the topic, and everything on the ROS side after the topic. Only the path from the ESP32-C3 into ROS 2 changes.

```mermaid
flowchart LR
    subgraph cam["XIAO Vision AI Camera"]
        OV["OV5647"] --> VAI["Grove Vision AI V2<br/>gesture model"] --> ESP["XIAO ESP32-C3<br/>debouncer"]
    end
    subgraph mac["Mac, ROS 2 Jazzy"]
        BR["gesture_bridge<br/>Python, v1"]
        AG["micro-ROS agent<br/>v2"]
        BEH["gesture_behavior<br/>mapping, 2 s watchdog"]
        SIM["turtlesim, RViz2, Gazebo"]
    end
    ESP -->|"v1: USB serial, JSON lines"| BR
    ESP -.->|"v2: Wi-Fi UDP 8888, XRCE-DDS"| AG
    BR -->|"/gesture/event"| BEH
    AG -->|"/gesture/event"| BEH
    BEH -->|"velocity or joint commands"| SIM
```

| Part | v1 | v2 |
|---|---|---|
| Device framework | Arduino | ESP-IDF with FreeRTOS tasks |
| Vision AI V2 client | Seeed Arduino SSCMA library | Custom AT client over UART |
| Debounce logic | Same C++ files in `firmware/common/` | Same C++ files in `firmware/common/` |
| Device to host | USB serial, JSON lines | Wi-Fi UDP to the micro-ROS agent |
| Publisher of `/gesture/event` | `gesture_bridge` on the Mac | The ESP32-C3 itself |
| Timestamp source | Mac receive time | Device time, synced with the agent |

## Interface contract

The one thing both versions must agree on. A change to it goes into firmware v1, firmware v2, and the bridge in the same commit.

| | |
|---|---|
| Topic | `/gesture/event` |
| Type | `gesture_msgs/msg/Gesture` |
| QoS | Reliable, keep last 10, volatile |
| When published | Immediately when the confirmed gesture changes, plus a heartbeat with the current state every 1 s |
| `frame_id` | `gesture_camera` |

```
uint8 PAPER=0
uint8 ROCK=1
uint8 SCISSORS=2
uint8 NONE=255

std_msgs/Header header
uint8 gesture        # one of the constants above
float32 confidence   # 0.0 to 1.0
float32 bbox_cx      # normalized box center, 0.0 to 1.0
float32 bbox_cy
```

The heartbeat is what makes silence meaningful. The behavior node's watchdog stops the robot after 2 s, or two missed heartbeats, without a message. It also lets a node that starts late learn the current gesture within a second.

## Hardware and software

- **Camera:** XIAO Vision AI Camera, which is a Grove Vision AI V2 (Himax WiseEye2), a XIAO ESP32-C3, and an OV5647 sensor
- **Model:** SenseCraft AI Gesture Detection (rock, paper, scissors), deployed from the SenseCraft web tool
- **Dev machine:** M4 Mac running ROS 2 Jazzy natively through [RoboStack](https://robostack.github.io/) and pixi
- **Simulation:** turtlesim and RViz2 through phase 4, then Gazebo Harmonic
- **Firmware v1:** Arduino IDE with the Arduino-ESP32 core and the Seeed Arduino SSCMA library
- **Firmware v2:** ESP-IDF 5.4 or newer with `micro_ros_espidf_component` (jazzy branch)

## Repository layout

```
gesture_robot/
├── pixi.toml, pixi.lock        # ROS 2 Jazzy environment for the Mac
├── firmware/
│   ├── common/                 # gesture_debouncer.h/.cpp, shared by v1 and v2
│   └── v1_arduino/
│       └── gesture_camera_v1/  # Arduino sketch; debouncer files are symlinks into common/
├── ros2_ws/src/
│   ├── gesture_msgs/           # the Gesture.msg interface contract
│   ├── gesture_bridge/         # v1: reads JSON over USB, publishes /gesture/event
│   ├── gesture_behavior/       # C++ node: gestures -> velocity or joint trajectory
│   ├── gesture_sim/            # hand xacro, ros2_control config, RViz view
│   └── gesture_bringup/        # one launch file for the whole stack
├── scripts/                    # accuracy_trials.py, latency_ros.py, benchmark_latency.py, agent build helpers
└── tests/
    ├── debouncer_test.cpp      # host unit tests for the debouncer (C++)
    └── bridge_parser_test.py   # host unit tests for the bridge parser (Python)
```

## Firmware v1

### Debouncer

Detection models flicker between classes on transitional frames, so the device only reports a gesture after seeing it for several frames in a row.

- A gesture is confirmed after **5 consecutive frames** of the same class at **0.60 confidence or higher**.
- A single missed frame doesn't break a streak. A gap longer than 500 ms clears it, so frames on either side of a dropout never count as consecutive.
- After **500 ms** with no usable detection, it reports `NONE` once.
- Model classes map 0 to paper, 1 to rock, 2 to scissors, and anything else to none. `map_class()` is the only place that knows this order.
- It's plain C++ with no Arduino or ESP-IDF calls, so both firmware versions compile the same files and it runs in host unit tests. Timestamps use unsigned arithmetic, so `millis()` wrapping after 49.7 days is handled.

### Serial output

One JSON line per gesture change, plus a heartbeat every second:

```json
{"g":1,"c":0.87,"x":0.512,"y":0.430,"t":48213}
```

`g` is the gesture constant from the message definition, `c` the confidence, `x` and `y` the normalized box center, and `t` the device's `millis()` for debugging. Heartbeats repeat the values from the last change.

### What the hardware showed

None of these were documented reliably, so each was measured on the device:

- **Box `x` and `y` are the center, in a 240×240 frame.** The model's input is 192×192, but the camera rescales boxes to the preview frame before sending them.
- **Scores arrive as 0 to 100**, and the class order is paper 0, rock 1, scissors 2.
- **The camera has its own confidence threshold.** It's device state (`AT+TSCORE`), set from the SenseCraft web tool and kept in flash across power cycles. It's set to 50 so that the debouncer's 0.60 is the threshold that decides.
- **The SSCMA library's `invoke()` arguments are easy to get backwards.** The library builds `AT+INVOKE=<times>,<!filter>,<filter>`, so `AI.invoke(1, false, false)` asks the camera to reply only when the result changes and to include the image. `AI.invoke(1, true, false)` sends `AT+INVOKE=1,0,1`: every frame, results only.

### Flashing

1. In the Arduino IDE, install the **esp32** board package by Espressif Systems and the **Seeed Arduino SSCMA** library. Accept its ArduinoJson dependency.
2. Open `firmware/v1_arduino/gesture_camera_v1/gesture_camera_v1.ino`. The two debouncer files in that folder are symlinks into `firmware/common/`, so don't copy the sketch elsewhere or use Save As.
3. Select board **XIAO_ESP32C3**, keep **USB CDC On Boot** enabled, and pick the `/dev/cu.usbmodem…` port.
4. Upload. If it can't sync, hold BOOT, tap RESET, release BOOT, and try again.
5. Open the Serial Monitor at 115200 baud. Set `LOG_RAW_BOXES` to 1 to also print every raw box.

## Behavior node

`gesture_behavior` (C++, rclcpp) subscribes to `/gesture/event` and drives the robot:

- **Change detection.** It holds the active gesture. A heartbeat carrying the same gesture only refreshes the watchdog; it does not re-trigger anything.
- **Velocity output.** A 10 Hz timer publishes the active gesture's velocity as `geometry_msgs/Twist` on `cmd_vel_topic`. `NONE` publishes zero. Turtlesim needs a continuous stream, so this publishes every tick, not only on change.
- **Watchdog.** A 5 Hz timer drops the active gesture to `NONE` (stop) when no message has arrived for `watchdog_timeout_s` (2 s, two missed heartbeats). This is what stops the robot when the camera is unplugged.
- **Mapping.** The topic and the per-gesture velocities load from a per-robot YAML (`config/turtlesim.yaml`), so remapping needs no rebuild.

The hand's `JointTrajectory` output lands in phase 4 (below). `TwistStamped` output, for TurtleBot3 setups that expect it on `/cmd_vel` instead of `Twist`, is still deferred to phase 4's Gazebo half, where a sim that needs it exists to test against.

### Running the stack

```bash
pixi shell
cd ros2_ws && colcon build && source install/setup.zsh
ros2 launch gesture_bringup bringup.launch.py transport:=serial port:=/dev/cu.usbmodemXXXX robot:=turtlesim
```

Rock stops the turtle, paper drives it forward, scissors rotates it, and unplugging the camera stops it within 2 s.

### macOS build note

On RoboStack (conda) macOS, a C++ node that uses a message package can abort at startup with `symbol not found in flat namespace '_PyExc_RuntimeError'`. The message package's CMake targets transitively pull in their `rosidl_generator_py` libraries, which load at startup but need libpython, which a standalone C++ binary doesn't link. `gesture_behavior/CMakeLists.txt` links only the `__rosidl_typesupport_cpp` targets and adds `-Wl,-dead_strip_dylibs`, which drops the unused Python libraries from the load commands. The real typesupport is loaded by the middleware at runtime, so this is safe, and it matches how the prebuilt RoboStack binaries are linked.

## Hand mimic (RViz2)

`gesture_sim` holds a five-finger hand (`urdf/simple_hand.urdf.xacro`): a palm with two revolute joints per finger (`thumb_j1`/`thumb_j2`, `index_j1`/`index_j2`, `middle_j1`/`middle_j2`, `ring_j1`/`ring_j2`, `pinky_j1`/`pinky_j2`), both joints in a finger always moving together. `ros2_control`'s `mock_components/GenericSystem` backs it for now, driven by a `joint_trajectory_controller`; `gz_ros2_control` takes over the same joints once Gazebo joins in phase 4's second half, with no change to the hand model, the controller config, or the behavior node.

| Gesture | Every joint (rad) |
|---|---|
| Rock | 1.4 (every finger curled) |
| Paper | 0.0 (every finger straight) |
| Scissors | Index and middle 0.0; thumb, ring, and pinky 1.4 |

`gesture_behavior` picks this output over `Twist` from the same `robot` parameter that already selected the YAML file: `config/hand.yaml` sets `robot: hand`, which switches the node to publish one `JointTrajectory` point on `/hand_controller/joint_trajectory` whenever the confirmed gesture changes. Unlike the turtlesim/TurtleBot3 path, the watchdog dropping to `NONE` does not move the hand: a static hand has no safety reason to react to a lost signal, so it just holds its last pose.

```bash
pixi shell
cd ros2_ws && colcon build && source install/setup.zsh
ros2 launch gesture_bringup bringup.launch.py transport:=serial port:=/dev/cu.usbmodemXXXX robot:=hand
```

This starts `robot_state_publisher`, a standalone `controller_manager` (mock hardware, no Gazebo yet), the `joint_state_broadcaster` and `hand_controller` spawners, `gesture_behavior`, and RViz2 with a saved view. Each gesture mimics on the hand within about a second.

### In Gazebo

Add `use_gazebo:=true` and the same hand runs in Gazebo Harmonic, driven by real physics through `gz_ros2_control` instead of mock hardware — no change to the model, controllers, or behavior node:

```bash
ros2 launch gesture_bringup bringup.launch.py transport:=serial port:=/dev/cu.usbmodemXXXX robot:=hand use_gazebo:=true
```

The launch starts a headless Gazebo server, spawns the hand, bridges the simulation `/clock`, and opens RViz2 as the viewer. A few macOS-specific notes:

- **The Gazebo GUI (`gz sim -g`) does not render on macOS** — the conda build's OGRE/Metal engine fails to load, so the window is blank. RViz2 is the viewer instead (its own OGRE works), showing the hand on Gazebo's `/joint_states` and `/tf`. The simulation itself is unaffected.
- The launch adds the conda `lib` dir to `GZ_SIM_SYSTEM_PLUGIN_PATH` so Gazebo finds the `gz_ros2_control` plugin, which RoboStack ships but doesn't put on that path.
- The hand's `<gazebo>` block sets `position_proportional_gain` to 0.5 (the 0.1 default barely moves the joints), and the palm is lifted off the ground so the fingers have room to curl without colliding with the ground plane.

## TurtleBot3 (Gazebo)

`robot:=turtlebot3` drives a TurtleBot3 Burger in the same Gazebo world instead of the hand — the mobile counterpart to the hand, selected the same way turtlesim and the hand are. It reuses the phase 3 velocity path: `gesture_behavior` loads `config/turtlebot3.yaml` and publishes `Twist` on `/cmd_vel`, and a `ros_gz_bridge` forwards that to the Burger's `DiffDrive` plugin.

```bash
ros2 launch gesture_bringup bringup.launch.py transport:=serial port:=/dev/cu.usbmodemXXXX robot:=turtlebot3
```

`robot:=turtlebot3` implies Gazebo, so no `use_gazebo:=true` is needed. Paper drives forward (0.15 m/s), scissors rotates (0.6 rad/s), rock stops, and the watchdog stops the robot within 2 s of losing the gesture stream. RViz2 opens as the viewer (the Gazebo GUI limitation above applies), showing the Burger drive with an odometry trail.

| Part | How |
|---|---|
| Model | The **stock** TurtleBot3 Burger, spawned unmodified |
| LIDAR | Not removed from the model — instead `gesture_world.sdf` omits Gazebo's sensors system plugin, so the declared GPU lidar never initializes the render engine (which is what crashes Gazebo Harmonic on macOS). The `DiffDrive` and joint-state plugins are per-model and unaffected. |
| Command type | Plain `Twist` — the `DiffDrive` plugin takes `gz.msgs.Twist`, bridged from `geometry_msgs/Twist`, so no `TwistStamped` is needed |
| Visualization | `robot_state_publisher` (the Burger URDF from `turtlebot3_gazebo`) plus RViz2, driven by `/tf`, `/odom`, and `/joint_states` bridged from Gazebo |

The hand and TurtleBot3 run as separate `robot:=` options, one at a time, matching how every robot in the project is selected — not both in one scene.

## Firmware v2 (micro-ROS) — in progress

v2 replaces the v1 serial bridge: the ESP32-C3 publishes `/gesture/event` itself over Wi-Fi via micro-ROS (XRCE-DDS to a micro-ROS agent running on the Mac), with nothing downstream changed. Select it with `transport:=microros`, which starts the agent instead of the serial bridge:

```bash
ros2 launch gesture_bringup bringup.launch.py transport:=microros robot:=turtlesim
```

Status: the transport is proven end-to-end (migration steps M1–M2). The agent builds and runs on the Mac, and the micro-ROS `int32_publisher` example flashed to the ESP32-C3 publishes over Wi-Fi and is received by `ros2 topic echo`. The actual gesture firmware (AT client + shared debouncer over micro-ROS) is M3–M5, still to come.

### Building the micro-ROS agent

No prebuilt `ros-jazzy-micro-ros-agent` exists for osx-arm64, so it's built from source into `ros2_ws`. `scripts/build_agent.sh` clones the two repos (gitignored, not project source), applies the macOS fixes below, and builds:

```bash
pixi shell
scripts/build_agent.sh
```

Two macOS/RoboStack fixes are needed and are applied by that script:

- **`fmt` 12.x is too new for the pinned XRCE-DDS agent** — its endpoint logging won't compile under fmt 10+. The script disables that logger profile (`UAGENT_LOGGER_PROFILE=OFF`) in the agent's CMake.
- **The agent aborts at startup with `symbol not found: _PyExc_RuntimeError`** — it links Python typesupport libraries (`rosidl_generator_py`) it never uses, which need libpython a C++ binary doesn't have. Building with `-Wl,-dead_strip_dylibs` drops them from the load commands — the same fix used for the C++ behavior node.

### ESP-IDF on this Mac (notes)

The firmware builds with ESP-IDF 5.4 and the `micro_ros_espidf_component` (jazzy). A few macOS-specific gotchas when building the micro-ROS library:

- **Use Python 3.9–3.12, not 3.14** — ESP-IDF 5.4's installer doesn't support Homebrew's 3.14; point `get_idf` at a pyenv 3.12.
- **Install the micro-ROS build tools into the ESP-IDF venv**: `pip install catkin_pkg colcon-common-extensions lark empy==3.3.4`.
- **Force the venv Python for the library build** — macOS cmake otherwise grabs Homebrew's framework Python (no `catkin_pkg`); the component's `libmicroros.mk` colcon commands need `-DPython3_EXECUTABLE=$(which python3)`.
- **Use `g++`, not `gcc`, for the host C++ build** — the component defaults `CMAKE_CXX_COMPILER=gcc`, which on macOS doesn't link libc++; switch it to `g++`.

## Running the tests

Both test files are self-contained runners with no framework to install, and neither needs the ROS environment. From the repo root:

```bash
# Debouncer (C++)
mkdir -p build && g++ -std=c++17 -Wall -Wextra -Werror -Ifirmware/common tests/debouncer_test.cpp firmware/common/gesture_debouncer.cpp -o build/debouncer_test && build/debouncer_test

# Bridge line parser (Python)
python3 tests/bridge_parser_test.py
```

The 24 debouncer tests cover flicker, low scores, the score threshold, a single missed frame, gaps that break a streak, the 500 ms timeout, switching gestures, unknown classes, and `millis()` wraparound.

The bridge parser tests cover the wire-format contract: each gesture parsing, extra fields ignored, and dropping garbage, missing fields, bad types, and out-of-range gestures. That last case matters because this ROS build does not range-check `uint8`, so an out-of-range gesture would otherwise wrap (300 -> 44) at serialization. The parser (`gesture_bridge/parser.py`) is deliberately ROS-free so it can be tested this way; the full serial-read and publish path is checked with a pseudo-terminal harness that does need the ROS environment.

## Accuracy test

The unit tests check the code. This test measures the whole detection path, the camera's model and the debouncer together, the way the robot experiences it. `scripts/accuracy_trials.py` scores each trial at `/gesture/event`. You type the gesture you're about to make, make it, and the script records the first gesture the system confirms within 3 seconds, or `none` if it confirms nothing. Negative trials (`n`) cover empty scenes and hand shapes that aren't gestures. An optional note on each trial records the pose or condition.

```bash
# With the stack running (see "Running the stack"), in a second pixi shell:
python3 scripts/accuracy_trials.py             # appends to accuracy_trials.csv (gitignored)
python3 scripts/accuracy_trials.py --summary   # print the confusion matrix again
```

### Results

80 trials on v1, at a fixed distance and lighting. **65 of 80 (81%) correct.**

| Intended \ Detected | Paper | Rock | Scissors | None | Correct |
|---|---|---|---|---|---|
| **Paper** | **20** | 0 | 0 | 0 | 20/20 |
| **Rock** | 0 | **10** | 3 | 6 | 10/19 |
| **Scissors** | 0 | 1 | **20** | 0 | 20/21 |
| **None** (negatives) | 3 | 0 | 2 | **15** | 15/20 |
| **Precision** | 20/23 | 10/11 | 20/25 | | |

Rock is the weak class, and the trial notes show that it depends on how the fist faces the camera:

| Rock pose (trial note) | Trials | Rock | Scissors | None |
|---|---|---|---|---|
| Plain fist | 10 | **8** | 0 | 2 |
| Back of hand | 3 | 1 | 1 | 1 |
| Fingers toward camera | 2 | 1 | 0 | 1 |
| Two fists | 2 | 0 | 0 | 2 |
| Bear claw, or not fully closed | 2 | 0 | 2 | 0 |

Each pose has only 1 to 3 trials, so this table shows a pattern, not precise rates. The camera's raw scores (set `LOG_RAW_BOXES` to 1 in the v1 sketch) explain the pattern:

- **Thumb toward the camera:** rock scores 81 to 88 on every frame and confirms after 5 frames, about 330 ms.
- **Back of hand:** rock scores 50 to 63, mostly below the debouncer's 0.60, and a competing scissors box (50 to 60) appears on the same hand. Too few frames clear the threshold to confirm, so the trial ends as `none`, or sometimes as scissors.
- **Fingers toward the camera, thumb tucked:** no box at all. The scores fall below the camera's own `AT+TSCORE` of 50.

### Findings

- **Only rock depends on the pose.** Paper got 4 of 4 trials with variations, such as two hands or a half-open hand. Scissors got 3 of 4, including with a pen in the hand. Rock is reliable only with the thumb toward the camera. The back-of-hand miss is a threshold problem: a real rock signal falls just under 0.60. The thumb-tucked miss is a model problem: the pre-trained model gives it no score, so no threshold change can fix it.
- **A missed rock still stops the robot.** In these misses the camera produced no usable box, so the debouncer reports `NONE` after 500 ms, and `NONE` stops a twist robot. The stop only comes later. The unsafe miss is rock read as scissors (3 of 19), which turns "stop" into "rotate".
- **Empty scenes never triggered, but shapes that resemble gestures always did.** All 15 empty or covered-camera negatives stayed `none`. All 5 shape negatives triggered: three or four fingers up read as scissors, and two hands in view read as paper. The model has only three classes, so any hand maps to the nearest one. With two hands in view, the firmware acts on the highest-scoring box. All 5 false triggers were paper or scissors, so each would move the robot.
- **The camera runs at about 12 to 13 fps**, measured from the raw-box log. The 5-frame confirmation therefore takes about 330 to 400 ms, which sets the floor for gesture-to-motion latency.

Possible fixes, not implemented:
- A lower threshold for rock only. A false rock only stops the robot, so rock is the safe class to accept with less confidence.
- Fine-tuning the model on rock in each orientation and on hard negatives. That is outside this project's scope (see Goals).

Until then, the supported rock pose is with the thumb toward the camera.

## Latency test

`scripts/latency_ros.py` times the ROS side: from each gesture change on `/gesture/event` to the behavior node's matching `cmd_vel`, with both times taken on the Mac's clock. The rest of the pipeline (the camera, the debouncer and the serial link) runs on the device, whose clock isn't synced to the Mac's, so the end-to-end number comes from a slow-motion video instead.

```bash
# With the stack running, in a second pixi shell. Ctrl-C prints the summary.
python3 scripts/latency_ros.py --csv latency_ros_v1.csv     # gitignored
```

For the video, the gesture is held behind a card, and the card is pulled away. A trial starts on the first frame where the camera's lens is uncovered, and ends on the frame where the `latency_ros.py` terminal prints the command. A stop trial slides the card back in front of the hand. The 120 fps recording gives 8.33 ms per frame.

### Results

Measured on v1:

| Measure | Trials | Median | Range |
|---|---|---|---|
| **Start: hand revealed → command sent** | 13 | **708 ms** | 575–1042 ms |
| Before ROS: camera, debouncer, serial | 13 | 642 ms | 558–942 ms |
| ROS side: behavior node | 13 | 56 ms | 11–100 ms |
| **Stop: hand hidden → stop command sent** | 6 | **675 ms** | 508–1133 ms |

The turtle moves within one turtlesim update (about 16 ms) of the command.

### Findings

- **About 90% of the start latency happens before ROS.** The debouncer's 5 frames take about 330 to 400 ms at the camera's 12 to 13 fps. The remaining ~250 ms is probably the camera's own delay from capture to result, plus frames blurred by the moving card. The video can't separate the two.
- **The ROS side is the behavior node's 10 Hz velocity timer**, which makes a new gesture wait 0 to 100 ms (median 61 ms over all 56 changes in the session). Publishing as soon as the gesture changes would save about 50 ms on average.
- **A stop takes the 500 ms timeout plus processing.** Its spread is wider, because from the phone's angle the card can appear to cover the lens slightly before or after it blocks the camera's view of the hand.
- **The biggest lever is `frames_to_confirm`.** Each frame removed saves about 80 ms, but lets more false triggers through (see Accuracy test).

[docs/benchmarks.md](docs/benchmarks.md#hand--robot-latency-v1) has the full breakdown, including which trials were excluded and why.

## Mac setup

The ROS 2 environment is pinned in `pixi.toml` and `pixi.lock`:

```bash
curl -fsSL https://pixi.sh/install.sh | sh
pixi install
pixi shell
```

Run all ROS 2 commands and `colcon build` inside `pixi shell`. Build ESP-IDF projects from a terminal outside it, so the ROS environment doesn't interfere.

## Failure handling

| Failure | Detected by | Result |
|---|---|---|
| Gesture flicker | Class changes between frames | The debouncer needs 5 matching frames |
| Hand leaves the frame | No usable box for 500 ms | The device reports `NONE` and the robot stops |
| Camera unplugged (v1) | Serial error in the bridge | The bridge retries every 2 s; the watchdog stops the robot |
| Wi-Fi or agent lost (v2) | Agent ping fails | The device waits for the agent; the watchdog stops the robot |
| Vision AI V2 stops sending | No inference result for 2 s | The device restarts inference |
| Corrupt serial data | JSON parse error | The line is dropped and counted |
