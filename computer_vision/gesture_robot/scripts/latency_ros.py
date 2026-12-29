#!/usr/bin/env python3
"""Measure the ROS-side share of gesture-to-motion latency.

Run inside `pixi shell` with the workspace sourced, while the stack is up with
a twist robot (turtlesim or turtlebot3):

    ros2 launch gesture_bringup bringup.launch.py transport:=serial port:=/dev/cu.usbmodemXXXX robot:=turtlesim
    python3 scripts/latency_ros.py              # Ctrl-C for the summary; rows go to latency_ros.csv
    python3 scripts/latency_ros.py --summary    # summary of the CSV only (plain Python, no ROS)

For each change on /gesture/event that changes what the robot should do, the
script times how long it takes the behavior node to publish the matching
command on the cmd_vel topic: paper -> forward, scissors -> rotate,
rock or NONE -> stop. Both times come from this machine's clock, so no clock
sync is needed. Changes that leave the command the same (rock -> NONE) are
skipped. Heartbeats repeat the current state at 1 Hz, so only changes in value
count.

This covers the behavior node, which publishes velocity from a 10 Hz timer,
plus the last DDS hop. It does not cover the camera, the debouncer, or the
serial/Wi-Fi link, because the device's clock isn't synced to this one.
Subtract this from the hand -> robot video time to get the camera + debouncer
+ transport share. Use one CSV per transport (--csv) so v1 and v2 don't mix.
"""
import argparse
import csv
import os
import statistics
import time
from collections import defaultdict
from datetime import datetime

EXPECTED = {'paper': 'forward', 'scissors': 'rotate', 'rock': 'stop', 'none': 'stop'}
ACTIONS = ['forward', 'rotate', 'stop']
FIELDS = ['timestamp', 'source', 'gesture', 'action', 'latency_ms']
MATCH_TIMEOUT_S = 1.0  # no matching command this long after a change counts as unmatched
EPS = 1e-6


def classify(twist):
    lin, ang = twist.linear.x, twist.angular.z
    if abs(lin) < EPS and abs(ang) < EPS:
        return 'stop'
    if lin > EPS and abs(ang) < EPS:
        return 'forward'
    if abs(lin) < EPS and abs(ang) > EPS:
        return 'rotate'
    return 'other'


# --- CSV and summary (no ROS needed) -----------------------------------------

def load(path):
    if not os.path.exists(path):
        return []
    with open(path, newline='') as f:
        return list(csv.DictReader(f))


def append(path, row):
    new = not os.path.exists(path) or os.path.getsize(path) == 0
    with open(path, 'a', newline='') as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)


def stats_line(label, xs):
    xs = sorted(xs)
    n = len(xs)
    p95 = xs[min(n - 1, int(0.95 * n))]
    return (f'  {label:<8} n={n:<4} median {statistics.median(xs):5.1f} ms   '
            f'mean {statistics.mean(xs):5.1f}   min {xs[0]:5.1f}   '
            f'p95 {p95:5.1f}   max {xs[-1]:5.1f}')


def summary(rows, path):
    print(f'\n=== ROS-side latency: gesture change -> matching cmd_vel ({path}) ===')
    if not rows:
        print('no timed changes')
        return
    by_source = defaultdict(list)
    for r in rows:
        by_source[r['source']].append(r)
    for source, rs in by_source.items():
        print(f'source: {source}')
        print(stats_line('all', [float(r['latency_ms']) for r in rs]))
        for action in ACTIONS:
            xs = [float(r['latency_ms']) for r in rs if r['action'] == action]
            if xs:
                print(stats_line(action, xs))


# --- Live measurement (ROS) --------------------------------------------------

class Tracker:
    """Pairs gesture changes with the next matching command. Single-threaded."""

    def __init__(self, node, names, csv_path, rows):
        self.node = node
        self.names = names
        self.csv_path = csv_path
        self.rows = rows
        self.session = 0
        self.source = None       # publisher node of /gesture/event, looked up once
        self.gesture = None      # last gesture value seen; None until the first message
        self.action = None       # action of the last command seen; None until the first
        self.pending = None      # (t_change, gesture name, expected action)
        self.last_cmd_t = None
        self.cmd_periods_ms = []
        self.skipped = self.superseded = self.unmatched = 0

    def lookup_source(self):
        if self.source is None:
            infos = self.node.get_publishers_info_by_topic('/gesture/event')
            if infos:
                self.source = ','.join(sorted({i.node_name for i in infos}))
        return self.source or 'unknown'

    def on_gesture(self, msg):
        now = time.monotonic()
        if msg.gesture == self.gesture:
            return  # a heartbeat repeating the current state
        first = self.gesture is None
        self.gesture = msg.gesture
        if first:
            return  # the state at startup, not a change
        name = self.names.get(msg.gesture, 'none')  # unknown gestures stop the robot
        expected = EXPECTED[name]
        if self.pending is not None:
            self.superseded += 1  # changed again before the robot was commanded
            self.pending = None
        if self.action is None or expected == self.action:
            self.skipped += 1     # the command doesn't change, e.g. rock -> NONE
            return
        self.pending = (now, name, expected)

    def on_cmd(self, msg):
        now = time.monotonic()
        if self.last_cmd_t is not None:
            self.cmd_periods_ms.append((now - self.last_cmd_t) * 1000)
        self.last_cmd_t = now
        self.action = classify(msg)
        p = self.pending
        if p is None or self.action != p[2]:
            return
        self.pending = None
        ms = (now - p[0]) * 1000
        row = {
            'timestamp': datetime.now().isoformat(timespec='seconds'),
            'source': self.lookup_source(),
            'gesture': p[1],
            'action': p[2],
            'latency_ms': f'{ms:.1f}',
        }
        self.rows.append(row)
        self.session += 1
        append(self.csv_path, row)
        print(f'  {p[1]:<9} -> {p[2]:<8} {ms:6.1f} ms')

    def check_timeout(self):
        p = self.pending
        if p is not None and time.monotonic() - p[0] > MATCH_TIMEOUT_S:
            print(f'  {p[1]:<9} -> no {p[2]} command within {MATCH_TIMEOUT_S:.0f} s '
                  f'-- is gesture_behavior running?')
            self.unmatched += 1
            self.pending = None

    def report(self):
        print(f'\nthis session: {self.session} timed, {self.skipped} skipped (command '
              f'unchanged), {self.superseded} superseded, {self.unmatched} unmatched')
        if self.cmd_periods_ms:
            print(f'cmd_vel period: median {statistics.median(self.cmd_periods_ms):.1f} ms '
                  f'over {len(self.cmd_periods_ms) + 1} messages')
        else:
            print('cmd_vel: no messages -- check --cmd-topic and that robot is a twist robot')


def run(args):
    import rclpy
    from rclpy.executors import ExternalShutdownException
    from rclpy.qos import HistoryPolicy, QoSProfile, ReliabilityPolicy

    from geometry_msgs.msg import Twist
    from gesture_msgs.msg import Gesture

    names = {Gesture.PAPER: 'paper', Gesture.ROCK: 'rock',
             Gesture.SCISSORS: 'scissors', Gesture.NONE: 'none'}

    rclpy.init()
    node = rclpy.create_node('gesture_latency_ros')
    rows = load(args.csv)
    tracker = Tracker(node, names, args.csv, rows)
    # Match the contract: reliable, keep last 10.
    qos = QoSProfile(
        reliability=ReliabilityPolicy.RELIABLE,
        history=HistoryPolicy.KEEP_LAST,
        depth=10,
    )
    node.create_subscription(Gesture, '/gesture/event', tracker.on_gesture, qos)
    node.create_subscription(Twist, args.cmd_topic, tracker.on_cmd, 10)
    node.create_timer(0.1, tracker.check_timeout)

    print(f'timing /gesture/event -> {args.cmd_topic} ... Ctrl-C for the summary')
    print(f'results -> {args.csv} ({len(rows)} already recorded)\n')
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        tracker.report()
        summary(rows, args.csv)
        node.destroy_node()
        rclpy.try_shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--csv', default='latency_ros.csv',
                        help='results file; rows are appended (default: %(default)s)')
    parser.add_argument('--cmd-topic', default='/turtle1/cmd_vel',
                        help='velocity topic of the behavior node; /cmd_vel for '
                             'turtlebot3 (default: %(default)s)')
    parser.add_argument('--summary', action='store_true',
                        help='print the summary of the results file and exit')
    args = parser.parse_args()
    if args.summary:
        summary(load(args.csv), args.csv)
    else:
        run(args)


if __name__ == '__main__':
    main()
