"""Explore arm moves (2026-11-19, Stacey: "add back in the robot arm movements... power isn't an issue anymore").
One background worker submits compact sequences to the motion-safety arm worker.
motion-safety still decides everything (ACTIVE plus fresh heartbeat, joint limits, easing, STOP cancels).
Never touches the wheels and never blocks the drive loop: cue() only drops a name in a one-slot queue.
EXPLORE_ARMS=0 turns it off."""
import os, threading, time, logging
log = logging.getLogger("explore_arms")
ON = os.environ.get("EXPLORE_ARMS", "1") == "1"
COOLDOWN_S = float(os.environ.get("EXPLORE_ARMS_COOLDOWN_S", "10"))   # quiet time between gestures
STRUT_S = float(os.environ.get("EXPLORE_ARMS_STRUT_S", "25"))        # cruising this long with no gesture: strut
# Elbow-only cues keep the shoulders down; the safety service also enforces the travel envelope.
MOVES = {
    "start": [{"le": 50, "re": 130}, {"le": 60, "re": 120}, {"le": 50, "re": 130}],
    "phew": [{"re": 130}],
    "edge": [{"re": 110}, {"re": 125}],
    "strut": [{"le": 50}, {"le": 60, "re": 130}],
}
MOVES["recovered"] = MOVES["phew"]


class Arms:
    def __init__(self, call, clock=time.time, on=None, talk=None):
        self.call, self.clock, self.talk = call, clock, talk
        self.on = ON if on is None else on
        self.active = False
        self.pending = None
        self.last = 0.0
        self.cv = threading.Condition()
        self.thread = None
        self.directed = bool(talk and talk.directed)
        self.session = 0
        self.allow_strut = True

    def begin(self, allow_strut=True):
        """Explore started: worker runs, opens with the start pump."""
        if not self.on: return
        if self.talk and not self.directed: self.talk.begin()
        with self.cv:
            self.active = True
            self.allow_strut = allow_strut
            self.session += 1
            self.last = self.clock()
            self.pending = "start"
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._loop, daemon=True); self.thread.start()
            self.cv.notify()

    def end(self, announce=True):
        with self.cv:
            was = self.active
            self.active = False; self.pending = None; self.cv.notify()
        if announce and was and self.talk and not self.directed: self.talk.say("end")

    def cue(self, name):
        """Ask for a gesture. Dropped if one is waiting, one ran recently, or Explore is not running."""
        if not self.on or name not in MOVES: return False
        with self.cv:
            if not self.active or self.pending or self.clock() - self.last < COOLDOWN_S: return False
            self.pending = name; self.cv.notify(); return True

    def next_move(self):
        """The gesture to run now, or None. Strut when it has been quiet for STRUT_S."""
        if not self.active: return None
        if self.pending: return self.pending
        if self.allow_strut and self.clock() - self.last >= STRUT_S: return "strut"
        return None

    def _loop(self):
        while True:
            with self.cv:
                name = self.next_move()
                if name is None:
                    self.cv.wait(timeout=1.0); continue
                self.pending = None
            self.run(name)
            with self.cv: self.last = self.clock()

    def run(self, name):
        """Blocking gesture on the worker. Returns True when every step was accepted."""
        if self.directed:
            with self.cv:
                if not self.active: return False
                session = self.session
            if name == "start": self.talk.begin()  # Voice preference I/O stays on the worker.
            if not self.talk.offer_line(name): return False
            with self.cv:
                if not self.active or self.session != session: return False
        elif self.talk: self.talk.say(name)
        status, reply = self.call("/arm", {"frames": MOVES[name], "mode": "explore", "automatic": True})
        if status != 202:
            log.info("arms %s request declined or unconfirmed (HTTP %s)", name, status)
            return False
        log.info("arms %s requested id=%s", name, reply.get("result", {}).get("id"))
        return True
