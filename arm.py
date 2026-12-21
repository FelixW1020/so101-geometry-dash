"""Drive the follower for the Geometry Dash setup: stylus handoff, grip, moves in table coordinates.

    source ~/so101/config.sh
    $PY arm.py status                 # joints, tip position, gripper (read-only)
    $PY arm.py handoff                # fingers level and forward, gripper open: put the stylus in
    $PY arm.py grip                   # close slowly until the stylus stops the jaws, hold a bit past
    $PY arm.py squeeze 40             # hold the jaws 40 raw units (~3.5 deg) past where they met the stylus
    $PY arm.py release                # open the jaws (take the stylus out)
    $PY arm.py free                   # gripper motor off (move the jaw by hand); the arm keeps holding
    $PY arm.py tip 20 -5 10 --pitch 30   # tip to 20 cm forward, 5 cm to the arm's right, 10 cm up
    $PY arm.py lift 4                 # straight up 4 cm, tilt unchanged (negative: straight down)
    $PY arm.py freedrive              # all motors off after an 8 s countdown: hold the arm first, it drops
    $PY arm.py hold                   # motors back on exactly where the arm is (no move, no unfolding)
    $PY arm.py park                   # fold and release the motors (take the stylus out first)

The arm keeps holding after every command except `park`. Moves are slow (about 25 deg/s) and stop
when a joint falls behind its goal (something in the way). Table coordinates: cm in front of the
shoulder-pan axis, cm to the arm's LEFT, cm above the table.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # ~/so101, for so101_core
from so101_core import park as P  # noqa: E402

import kin  # noqa: E402
from kin import ARM, JOINTS, K, MID, CALIB, TABLE_Z, fk, solve, to_deg, to_raw  # noqa: E402

HERE = Path(__file__).resolve().parent
RIG = HERE / "rig.json"
SPEED = 280          # raw units per second for ordinary moves (~25 deg/s)
RATE = 50
UNFOLD = (-60.0, 60.0, 20.0)       # lift, elbow, wrist between the folded rest pose and work
HANDOFF = (24.0, 0.0, 16.0, 5.0)   # tip: forward, left, height, pitch (fingers level)
GRIP_OPEN = 0.45     # fraction of the gripper's range for the handoff (room for fingers)
BEHIND = 170         # raw units a joint may fall behind its goal before a move stops
HOT_C = 62           # stop long runs at this motor temperature (the motors cut out at 70 C)


def load_rig() -> dict:
    return json.loads(RIG.read_text()) if RIG.exists() else {}


def save_rig(**kw) -> dict:
    rig = load_rig()
    rig.update(kw)
    rig["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    RIG.write_text(json.dumps(rig, indent=2) + "\n")
    return rig


# Wrist roll (deg) at which the jaws open SIDEWAYS, so a stylus held upright between them hangs
# straight down. Measured 21 Dec 2026: at -74 deg the moving jaw is the lower one (jaws open up and
# down), so sideways is a quarter turn away, at about +16 deg; that is also where the wrist rests
# (rest pose +17.6, hand-video start pose +16), so the cables through the wrist are slack there.
# At -74 deg the roll motor strained against twisted cables and reached 55 C in ~10 minutes.
SIDEWAYS_ROLL = 16.0


def level_roll(q4=None) -> float:
    """Roll for a stylus hanging straight down from jaws that open sideways (see SIDEWAYS_ROLL).
    An earlier version derived this from the URDF's jaw frame and was a quarter turn off."""
    return SIDEWAYS_ROLL


class Arm:
    def __init__(self):
        port = os.environ.get("FOLLOWER_PORT")
        if not port:
            sys.exit("FOLLOWER_PORT is not set. Run `source ~/so101/config.sh` first.")
        self.bus = P.connect(port)
        self.goal: dict[str, int] = {}

    # -- reading
    def raw(self) -> dict[str, int]:
        return P.read_pose(self.bus)

    def deg(self) -> np.ndarray:
        return to_deg(self.raw())

    def temps(self) -> dict[str, int]:
        return {j: int(v) for j, v in self.bus.sync_read("Present_Temperature", normalize=False, num_retry=3).items()}

    def check_heat(self, limit: int = HOT_C) -> None:
        """Stop before a motor reaches its own 70 C cut-out (which would drop the arm). A hot reading is
        read twice more and only stops the run if it holds: on 21 Dec one read said >= 62 C between
        reads of 48-49 C and cancelled a test before it started."""
        first = self.temps()
        hot = [j for j, t in first.items() if t >= limit]
        if not hot:
            return
        reads = [first]
        for _ in range(2):
            time.sleep(0.05)
            reads.append(self.temps())
        still = {j: [r[j] for r in reads] for j in hot if all(r[j] >= limit for r in reads[1:])}
        if still:
            raise RuntimeError(f"motors too hot: {still} (C, three reads). Let them cool (park or relax) before going on.")
        print(f"(ignored an odd temperature read: {[(j, [r[j] for r in reads]) for j in hot]})")

    def holding(self) -> bool:
        t = self.bus.sync_read("Torque_Enable", normalize=False, num_retry=3)
        return all(int(v) == 1 for v in t.values())

    # -- taking over
    def start(self, unfold: bool = True) -> None:
        """Take over without a jump. Motors already holding (an earlier command) keep their goals
        rather than re-aiming at where the arm sagged to; motors that were off (e.g. the gripper
        after `arm.py free`) are aimed at where they are now."""
        on = {j: int(v) for j, v in self.bus.sync_read("Torque_Enable", normalize=False, num_retry=3).items()}
        goal = {j: int(v) for j, v in self.bus.sync_read("Goal_Position", normalize=False, num_retry=3).items()}
        now = self.raw()
        self.goal = {j: goal[j] if on[j] == 1 else now[j] for j in JOINTS}
        self.bus.sync_write("Goal_Position", self.goal, normalize=False, num_retry=3)
        if not all(v == 1 for v in on.values()):
            self.bus.enable_torque(num_retry=3)
        if unfold and self.folded():  # at rest: come up before reaching out
            self.move_joints({"shoulder_lift": UNFOLD[0], "elbow_flex": UNFOLD[1], "wrist_flex": UNFOLD[2]}, "unfolding")

    def folded(self) -> bool:
        """At the folded rest pose (lift -101, elbow +92, wrist -98 deg). The tapping poses also have
        the shoulder below -70 deg (-77 at the first tap spot), so the shoulder alone is not enough:
        on 21 Dec a `lift < -70` test 'unfolded' the arm from its tapping pose."""
        d = to_deg(self.goal)
        return d[1] < -90 and d[2] > 80 and d[3] < -70

    # -- moving
    def move_raw(self, target: dict[str, int], label: str = "", speed: float = SPEED, min_time: float = 0.8) -> None:
        start = dict(self.goal)
        target = {**start, **target}
        n = max(1, int(max(min_time, max(abs(target[j] - start[j]) for j in JOINTS) / speed) * RATE))
        t0 = time.perf_counter()
        for k in range(1, n + 1):
            s = k / n
            s = s * s * (3 - 2 * s)
            self.goal = {j: round(start[j] + (target[j] - start[j]) * s) for j in JOINTS}
            try:
                self.bus.sync_write("Goal_Position", self.goal, normalize=False)
            except Exception:  # noqa: BLE001  one dropped packet is fine; the next one catches up
                pass
            if k % 10 == 0:
                now = self.raw()
                behind = {j: now[j] - self.goal[j] for j in ARM if abs(now[j] - self.goal[j]) > BEHIND}
                if behind:
                    self.goal = now
                    self.bus.sync_write("Goal_Position", now, normalize=False, num_retry=3)
                    raise RuntimeError(f"stopped ({label}): joint fell behind by {behind} raw units. Is something in the way?")
            time.sleep(max(0.0, t0 + k / RATE - time.perf_counter()))
        time.sleep(0.3)

    def move_joints(self, deg: dict[str, float], label: str = "", speed: float = SPEED) -> None:
        self.move_raw(to_raw(deg.values(), list(deg.keys())), label, speed)

    def move_tip(self, fwd: float, left: float, height: float, pitch: float, roll: float | None = None,
                 label: str = "", speed: float = SPEED, seed=None) -> np.ndarray:
        q4 = solve(fwd, left, height, pitch, seed=seed)
        if q4 is None:
            raise RuntimeError(f"no arm pose puts the tip at {fwd:.1f} fwd, {left:.1f} left, {height:.1f} up, pitch {pitch:.0f}")
        if roll is None:
            roll = level_roll(q4)
        q = {j: v for j, v in zip(ARM, [*q4, roll])}
        self.move_joints(q, label or f"tip to {fwd:.1f}, {left:.1f}, {height:.1f}", speed)
        return np.array([*q4, roll])

    def tip_now(self) -> tuple[float, float, float, float]:
        """Where the arm is aiming the tip (its goals, not where it sagged to): fwd, left, height, pitch."""
        d = to_deg(self.goal)
        (r, z, pitch), xyz, _ = fk(d[:5])
        return float(xyz[0] - kin.PAN_X), float(xyz[1]), float(z - TABLE_Z), float(pitch)

    def line_to(self, fwd: float, left: float, height: float, pitch: float, roll: float | None = None,
                speed_cm: float = 5.0, speed_deg: float = 25.0, rate: float = 50.0, label: str = "") -> np.ndarray:
        """Move the tip along a straight line while turning the pitch evenly (unlike a joint move,
        which can swing the tip, and anything it holds, well off the line). The whole path is
        solved first; if any step is out of reach nothing moves. The motion eases in and out
        (peak `speed_cm` / `speed_deg`) and is written `rate` times a second in small steps. (Until
        21 Dec 14:10 it ran at constant speed in 2 mm steps 25 times a second, which looked jerky.)"""
        f0, l0, h0, p0 = self.tip_now()
        r0 = float(to_deg(self.goal)[4]) if roll is None else roll
        dist = float(np.linalg.norm([fwd - f0, left - l0, height - h0]))
        # an eased (smoothstep) move peaks at 1.5x its mean speed
        dur = max(1.5 * dist / speed_cm, 1.5 * abs(pitch - p0) / speed_deg, 0.25)
        n = int(max(2, np.ceil(dur * rate)))
        path, seed = [], None
        for k in range(1, n + 1):
            u = k / n
            s = u * u * (3 - 2 * u)
            q4 = solve(f0 + (fwd - f0) * s, l0 + (left - l0) * s, h0 + (height - h0) * s, p0 + (pitch - p0) * s, seed=seed)
            if q4 is None:
                raise RuntimeError(f"line move ({label}) refused: step {k}/{n} is out of reach")
            seed = q4[1:]
            path.append(to_raw([*q4, r0], ARM))
        t0 = time.perf_counter()
        check_every = max(1, int(rate / 5))
        for k, g in enumerate(path, 1):
            self.goal.update(g)
            try:
                self.bus.sync_write("Goal_Position", self.goal, normalize=False)
            except Exception:  # noqa: BLE001
                pass
            if k % check_every == 0:
                now = self.raw()
                behind = {j: now[j] - self.goal[j] for j in ARM if abs(now[j] - self.goal[j]) > BEHIND}
                if behind:
                    self.goal = now
                    self.bus.sync_write("Goal_Position", now, normalize=False, num_retry=3)
                    raise RuntimeError(f"stopped ({label}): joint fell behind by {behind} raw units. Is something in the way?")
            time.sleep(max(0.0, t0 + k / rate - time.perf_counter()))
        time.sleep(0.3)
        return np.array([*to_deg(self.goal)[:5]])

    def gripper_to(self, raw: int, speed: float = 150) -> None:
        lo, hi = CALIB["gripper"]["range_min"], CALIB["gripper"]["range_max"]
        self.move_raw({"gripper": int(min(hi - 30, max(lo + 10, raw)))}, "gripper", speed=speed, min_time=0.4)

    def grip_until_contact(self, squeeze: int = 30) -> tuple[int, int]:
        """Close in small steps until the jaws stop short of their goal (they met the stylus),
        then hold `squeeze` raw units (~2.6 deg) past that point. Returns (contact, hold) raw.
        (45 units held an Apple Pencil at 16% load but warmed the motor ~1 C every few minutes.)
        Writes the gripper's goal only: a Feetech servo switches its torque on when it is sent a goal,
        so writing every joint's goal (as this did until 21 Dec 14:58) locks an arm left in freedrive."""
        lo = CALIB["gripper"]["range_min"]
        g = self.goal["gripper"]
        lagging = 0
        while g > lo + 10:
            g -= 6
            self.goal["gripper"] = g
            self.bus.sync_write("Goal_Position", {"gripper": g}, normalize=False)
            time.sleep(0.03)
            now = self.bus.sync_read("Present_Position", ["gripper"], normalize=False, num_retry=3)["gripper"]
            lagging = lagging + 1 if now - g > 40 else 0
            if lagging >= 4:
                hold = max(lo + 10, int(now) - squeeze)
                self.goal["gripper"] = hold
                self.bus.sync_write("Goal_Position", {"gripper": hold}, normalize=False, num_retry=3)
                time.sleep(0.4)
                return int(now), hold
        raise RuntimeError("the jaws closed all the way without meeting anything: no stylus between them?")

    def park(self) -> None:
        if not self.folded():
            self.move_tip(16.0, 0.0, 14.0, 70.0, label="to the turning pose")
            self.move_joints({"shoulder_pan": 0.0, "shoulder_lift": UNFOLD[0], "elbow_flex": UNFOLD[1], "wrist_flex": UNFOLD[2]}, "folding")
        P.park(self.bus, hold=False)


def describe(arm: Arm) -> None:
    raw = arm.raw()
    d = to_deg(raw)
    (r, z, pitch), xyz, low = fk(d[:5])
    fwd, left = xyz[0] - kin.PAN_X, xyz[1]
    lo, hi = CALIB["gripper"]["range_min"], CALIB["gripper"]["range_max"]
    print("joints (deg): " + "  ".join(f"{j} {v:+.1f}" for j, v in zip(ARM, d[:5])))
    print(f"tip: {fwd:.1f} cm forward, {left:+.1f} cm left, {z - TABLE_Z:.1f} cm above the table, pitch {pitch:.0f} deg")
    print(f"gripper raw {raw['gripper']} ({100 * (raw['gripper'] - lo) / (hi - lo):.0f}% open); motors holding: {arm.holding()}")
    print("temperatures (C): " + "  ".join(f"{j} {t}" for j, t in arm.temps().items()))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["status", "handoff", "grip", "squeeze", "release", "free", "freedrive", "hold", "tip", "lift", "park"])
    ap.add_argument("xyz", nargs="*", type=float, help="for tip: forward left height (cm)")
    ap.add_argument("--pitch", type=float, default=0.0)
    ap.add_argument("--roll", type=float, default=None, help="wrist roll in deg (default: jaws close sideways)")
    ap.add_argument("--force", action="store_true", help="park even though rig.json says a stylus is held")
    args = ap.parse_args()

    arm = Arm()
    try:
        if args.cmd == "status":
            describe(arm)
            return
        if args.cmd == "free":
            arm.bus.disable_torque("gripper", num_retry=3)
            print("Gripper motor off: the jaw moves by hand. The rest of the arm is still holding.")
            return
        if args.cmd == "freedrive":
            for k in range(8, 0, -1):
                print(f"all motors off in {k} s: hold the arm, it will drop", flush=True)
                time.sleep(1)
            arm.bus.disable_torque(num_retry=3)
            save_rig(stylus_held=False)
            print("All motors off: the arm moves freely by hand. `arm.py hold` switches them back on where it is.")
            return
        if args.cmd == "hold":
            arm.start(unfold=False)
            describe(arm)
            print("Holding where it was left.")
            return
        arm.start()
        if args.cmd == "handoff":
            fwd, left, h, pitch = HANDOFF
            q = arm.move_tip(fwd, left, h, pitch, label="to the handoff pose")
            lo, hi = CALIB["gripper"]["range_min"], CALIB["gripper"]["range_max"]
            arm.gripper_to(round(lo + GRIP_OPEN * (hi - lo)))
            save_rig(handoff_deg=[round(float(v), 2) for v in q])
            print(f"Ready for the stylus: fingers level, {fwd:.0f} cm out, {h:.0f} cm up, roll {q[4]:.0f} deg, jaws open.")
            print("Put the stylus across the fingertips, pointing straight down, then run `arm.py grip`.")
        elif args.cmd == "grip":
            contact, hold = arm.grip_until_contact()
            save_rig(stylus_held=True, grip_contact_raw=contact, grip_hold_raw=hold)
            print(f"Gripping: jaws met the stylus at raw {contact}, holding at {hold}. Check it doesn't slide.")
        elif args.cmd == "squeeze":
            contact = load_rig().get("grip_contact_raw")
            if contact is None or len(args.xyz) != 1:
                sys.exit("squeeze needs one number (raw units past the contact point) and a stylus gripped with `arm.py grip`.")
            n = int(args.xyz[0])
            if not 0 <= n <= 60:
                sys.exit("keep the squeeze between 0 and 60 raw units (45 already warmed the motor ~1 C every few minutes).")
            arm.gripper_to(contact - n, speed=40)
            save_rig(grip_hold_raw=contact - n)
            time.sleep(0.5)
            load = arm.bus.sync_read("Present_Load", normalize=False, num_retry=3)["gripper"]
            print(f"Squeezing {n} raw units past contact (goal {contact - n}, jaw at {arm.raw()['gripper']}, load {load / 10:.1f}%).")
        elif args.cmd == "release":
            lo, hi = CALIB["gripper"]["range_min"], CALIB["gripper"]["range_max"]
            arm.gripper_to(round(lo + GRIP_OPEN * (hi - lo)))
            save_rig(stylus_held=False)
            print("Jaws open.")
        elif args.cmd == "tip":
            if len(args.xyz) != 3:
                sys.exit("tip needs: forward left height")
            arm.move_tip(*args.xyz, args.pitch, roll=args.roll)
            describe(arm)
        elif args.cmd == "lift":
            if len(args.xyz) != 1 or not -5 <= args.xyz[0] <= 8:
                sys.exit("lift needs one number of cm, -5 to 8 (negative goes down)")
            f, l, h, p = arm.tip_now()
            arm.line_to(f, l, h + args.xyz[0], p, level_roll() if args.roll is None else args.roll,
                        label=f"straight {'up' if args.xyz[0] > 0 else 'down'} {abs(args.xyz[0]):g} cm")
            describe(arm)
        elif args.cmd == "park":
            if load_rig().get("stylus_held") and not args.force:
                sys.exit("rig.json says the stylus is still held: `arm.py release` and take it out first, or --force.")
            arm.park()
            return
        print("Holding.")
    except (RuntimeError, KeyboardInterrupt) as e:
        print(f"\n{e or 'Interrupted'}\nThe arm is HOLDING where it is. Clear the way, then run the next command or `arm.py park`.")
        sys.exit(1)
    finally:
        arm.bus.disconnect(disable_torque=False)


if __name__ == "__main__":
    main()
