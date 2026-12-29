#!/usr/bin/env python3
"""Score gesture accuracy trials, including "no gesture" negatives.

Run inside `pixi shell` with the workspace sourced, while the stack is up:

    ros2 launch gesture_bringup bringup.launch.py transport:=microros robot:=turtlesim
    python3 scripts/accuracy_trials.py              # run trials, appended to accuracy_trials.csv
    python3 scripts/accuracy_trials.py --summary    # print the matrix only (plain Python, no ROS)

Each trial: take your hand out of view, type the intended label and press Enter,
then make the gesture (or the distractor) and hold it for the whole window.
Labels: p(aper), r(ock), s(cissors), n(one). Use n for negatives: an empty
scene, other hand shapes, transitions, or distractors. Anything after the label
is a free-form note, e.g. `n shape` or `p dim`, and the summary breaks results
down by note. `u` undoes the last trial; `q` (or Ctrl-C) quits and prints the
summary.

Scoring, at /gesture/event, so it covers the model and the debouncer together
(what the robot acts on):
  - A trial starts only from NONE on a live link. The debouncer reports only
    changes, so a gesture that is already confirmed would never show up.
  - The result is the first change to a gesture within the window, or `none`
    if there was none. Every change in the window is also logged.
  - Heartbeats repeat the current state at 1 Hz, so only changes in value
    count. A trial with no message near the end of its window is discarded,
    because a dead link would otherwise score every negative as correct.
"""
import argparse
import csv
import os
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime

ORDER = ['paper', 'rock', 'scissors', 'none']
KEYS = {
    'p': 'paper', 'paper': 'paper',
    'r': 'rock', 'rock': 'rock',
    's': 'scissors', 'scissors': 'scissors',
    'n': 'none', 'none': 'none',
}
UNSAFE = {'paper', 'scissors'}  # false triggers that move a twist robot; rock only stops it
FIELDS = ['timestamp', 'intended', 'detected', 'changes', 't_first_s', 'note']
WAIT_FOR_NONE_S = 5.0  # how long to wait for NONE before refusing to start
STALE_S = 2.5          # no message for this long (heartbeat is 1 Hz) means the link is down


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


def rewrite(path, rows):
    with open(path, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def frac(a, b):
    return f'{a}/{b} ({100 * a / b:.0f}%)' if b else 'n/a'


def summary(rows, path):
    print(f'\n=== accuracy: {len(rows)} trials ({path}) ===')
    if not rows:
        return
    detected_labels = ORDER + sorted({r['detected'] for r in rows} - set(ORDER))
    m = Counter((r['intended'], r['detected']) for r in rows)

    print('rows = intended, columns = detected (intended none = negative trials)')
    print(''.ljust(10) + ''.join(d.rjust(10) for d in detected_labels))
    for i in ORDER:
        print(i.ljust(10) + ''.join(str(m[i, d]).rjust(10) for d in detected_labels))

    correct = sum(m[l, l] for l in ORDER)
    print(f'\noverall correct: {frac(correct, len(rows))}')
    for g in ORDER[:3]:
        row_total = sum(m[g, d] for d in detected_labels)
        col_total = sum(m[i, g] for i in ORDER)
        print(f'{g:<9} recall {frac(m[g, g], row_total):<16} '
              f'precision {frac(m[g, g], col_total)}')

    neg = [r['detected'] for r in rows if r['intended'] == 'none']
    if neg:
        false = [d for d in neg if d != 'none']
        unsafe = sum(d in UNSAFE for d in false)
        print(f'negatives: {frac(len(false), len(neg))} false triggers '
              f'(unsafe paper/scissors: {unsafe}, rock/stop: {len(false) - unsafe})')
    else:
        print('negatives: none run yet, so precision ignores false triggers')

    by_note = defaultdict(list)
    for r in rows:
        if r['note']:
            by_note[r['note']].append(r['intended'] == r['detected'])
    if by_note:
        print('by note (correct/total):')
        for note, ok in sorted(by_note.items()):
            print(f'  {note:<20} {frac(sum(ok), len(ok))}')


# --- Live trials (ROS) -------------------------------------------------------

class Watcher:
    """Tracks /gesture/event. The callback runs on the executor thread."""

    def __init__(self, names):
        self.names = names
        self.lock = threading.Lock()
        self.state = None        # last gesture value seen; None until the first message
        self.last_msg = None     # monotonic time of the last message, heartbeats included
        self.trial_start = None  # monotonic start of the open window, or None
        self.changes = []        # (seconds into the window, label) seen during the window

    def name(self, value):
        return self.names.get(value, f'unknown({value})')

    def on_msg(self, msg):
        now = time.monotonic()
        with self.lock:
            self.last_msg = now
            if msg.gesture == self.state:
                return  # a heartbeat repeating the current state
            self.state = msg.gesture
            if self.trial_start is not None:
                self.changes.append((now - self.trial_start, self.name(msg.gesture)))

    def snapshot(self):
        with self.lock:
            return self.state, self.last_msg

    def live(self):
        _, last = self.snapshot()
        return last is not None and time.monotonic() - last < STALE_S

    def open_window(self):
        with self.lock:
            self.changes = []
            self.trial_start = time.monotonic()

    def close_window(self):
        with self.lock:
            self.trial_start = None
            return list(self.changes)


def wait_for_none(watcher, none_value):
    """Wait until the state is NONE on a live link. Returns False if it never is."""
    deadline = time.monotonic() + WAIT_FOR_NONE_S
    told = False
    while True:
        state, _ = watcher.snapshot()
        live = watcher.live()
        if live and state == none_value:
            return True
        if time.monotonic() >= deadline:
            if not live:
                print('  not started: no messages on /gesture/event -- is the camera '
                      'publishing? (check: ros2 topic info /gesture/event)')
            else:
                print(f'  not started: state is still {watcher.name(state)}; '
                      f'take your hand out of view and retry')
            return False
        if live and not told:
            print('  waiting for NONE -- take your hand out of view ...')
            told = True
        time.sleep(0.05)


def run_trials(args):
    import rclpy
    from rclpy.executors import ExternalShutdownException, SingleThreadedExecutor
    from rclpy.qos import HistoryPolicy, QoSProfile, ReliabilityPolicy

    from gesture_msgs.msg import Gesture

    names = {Gesture.PAPER: 'paper', Gesture.ROCK: 'rock',
             Gesture.SCISSORS: 'scissors', Gesture.NONE: 'none'}
    watcher = Watcher(names)

    rclpy.init()
    node = rclpy.create_node('gesture_accuracy_trials')
    # Match the contract: reliable, keep last 10.
    qos = QoSProfile(
        reliability=ReliabilityPolicy.RELIABLE,
        history=HistoryPolicy.KEEP_LAST,
        depth=10,
    )
    node.create_subscription(Gesture, '/gesture/event', watcher.on_msg, qos)
    executor = SingleThreadedExecutor()
    executor.add_node(node)

    def spin():
        try:
            executor.spin()
        except ExternalShutdownException:  # Ctrl-C shuts the context down
            pass

    threading.Thread(target=spin, daemon=True).start()

    rows = load(args.csv)
    print(f'accuracy trials -> {args.csv} ({len(rows)} already recorded), '
          f'window {args.window:.1f} s')
    print('labels: p paper, r rock, s scissors, n none (no gesture); '
          'add a note after the label, e.g. "n shape"')
    print('u undoes the last trial, q quits and prints the summary')
    print('each trial: hand out of view, press Enter, then make the gesture and hold it\n')

    try:
        while True:
            try:
                line = input('trial> ').strip()
            except EOFError:
                break
            if not line:
                continue
            cmd, _, note = line.partition(' ')
            cmd, note = cmd.lower(), note.strip()
            if cmd == 'q':
                break
            if cmd == 'u':
                if rows:
                    gone = rows.pop()
                    rewrite(args.csv, rows)
                    print(f'  removed: intended {gone["intended"]}, '
                          f'detected {gone["detected"]}  [{len(rows)} trials]')
                else:
                    print('  nothing to undo')
                continue
            intended = KEYS.get(cmd)
            if intended is None:
                print('  unknown label; use p, r, s, n, u or q')
                continue

            if not wait_for_none(watcher, Gesture.NONE):
                continue
            watcher.open_window()
            print(f'  GO: {intended} for {args.window:.1f} s')
            time.sleep(args.window)
            changes = watcher.close_window()
            if not watcher.live():
                print('  discarded: no messages during the window -- did the camera '
                      'disconnect? (check: ros2 topic info /gesture/event)')
                continue

            first = next(((t, l) for t, l in changes if l != 'none'), None)
            detected = first[1] if first else 'none'
            row = {
                'timestamp': datetime.now().isoformat(timespec='seconds'),
                'intended': intended,
                'detected': detected,
                'changes': '>'.join(l for _, l in changes),
                't_first_s': f'{first[0]:.2f}' if first else '',
                'note': note,
            }
            rows.append(row)
            append(args.csv, row)
            verdict = 'correct' if detected == intended else 'WRONG'
            when = f' at {first[0]:.2f} s' if first else ''
            print(f'  detected {detected}{when} -> {verdict}  [{len(rows)} trials]')
    except KeyboardInterrupt:
        print()
    finally:
        summary(rows, args.csv)
        executor.shutdown(timeout_sec=1.0)
        node.destroy_node()
        rclpy.try_shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--csv', default='accuracy_trials.csv',
                        help='results file; trials are appended (default: %(default)s)')
    parser.add_argument('--window', type=float, default=3.0,
                        help='seconds to watch for a change after Enter (default: %(default)s)')
    parser.add_argument('--summary', action='store_true',
                        help='print the summary of the results file and exit')
    args = parser.parse_args()
    if args.window <= 0:
        parser.error('--window must be positive')
    if args.summary:
        summary(load(args.csv), args.csv)
    else:
        run_trials(args)


if __name__ == '__main__':
    main()
