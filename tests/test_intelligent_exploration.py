"""Explore policy and integration tests with a fake clock, camera and safety API."""
import pathlib
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi"))
import explore_navigation as nav
import explorer

READY = {"state": "ACTIVE", "armed": True, "mode": "explore", "sonar_cm": 120, "sonar_age_ms": 0}


def motion(sample, kind="translation", forward=1, turn=0, age=0.05):
    return dict(sample=sample, kind=kind, forward=forward, turn=turn, age_s=age, dt_s=0.25)


def hint(left=None, center=None, right=None, edges=()):
    ranges = dict(left=left, center=center, right=right)
    return dict(left="wood", center="wood", right="wood", near_cm=ranges, _wheel_edges=edges,
                range_state={side: "open" if cm is None else "edge" for side, cm in ranges.items()})


class MotionEvidence(unittest.TestCase):
    def test_unique_delivered_frames_verify_signed_turn_and_backup(self):
        for direction, sent, sample in (("left", (-130, 130), motion(1, "turning", 0, -1)),
                                        ("reverse", (-110, -110), motion(1, forward=-1))):
            phase = nav.MotionWindow(direction, 10)
            state = dict(READY, drive_sent=sent)
            self.assertEqual(phase.observe(state, sent, sample, 10.3, 10.3), ("observed", 0.25))
            self.assertIsNone(phase.observe(state, sent, sample, 10.5, 10.5))
            self.assertEqual(phase.result, "observed")

    def test_old_or_wrong_axis_movement_does_not_verify_turn(self):
        phase = nav.MotionWindow("right", 10)
        sent = (140, -140)
        state = dict(READY, drive_sent=sent)
        self.assertIsNone(phase.observe(state, sent, motion(1, "turning", 0, 1, age=0.4), 10.1, 10.1))
        self.assertEqual(phase.observe(state, sent, motion(2), 10.4, 10.4)[0], "other_motion")
        self.assertEqual(phase.result, "unverified")

    def test_stationary_without_delivery_evidence_is_not_a_stall(self):
        phase = nav.MotionWindow("reverse", 10)
        visual = motion(1, "stationary", 0)
        self.assertEqual(phase.observe(dict(READY, drive_sent=(110, 110)), (110, 110),
                                       visual, 10.3, 10.3)[0], "unconfirmed_command")
        self.assertEqual(phase.result, "command_unconfirmed")
        self.assertFalse(phase.stationary_s)

    def test_fresh_changing_echo_conflicts_with_camera_stationarity(self):
        phase = nav.MotionWindow("forward", 10)
        sent = (110, 110)
        phase.observe(dict(READY, drive_sent=sent), sent, None, 10.1, 10.1)
        got = phase.observe(dict(READY, drive_sent=sent, sonar_cm=110), sent,
                            motion(1, "stationary", 0), 10.4, 10.4)
        self.assertEqual(got[0], "conflicting_sonar")

    def test_real_forward_evidence_resets_budget_only_after_clear_progress(self):
        policy = nav.Navigation()
        policy.start_attempt(10)
        policy.finish_attempt(11, ["observed"])
        policy.forward = nav.MotionWindow("forward", 20)
        policy.command = (110, 110)
        s = dict(READY, drive_sent=policy.command)
        self.assertIsNone(policy.observe_forward(s, motion(1), 20.25, False, 20.25))
        self.assertLess(policy.pending_forward_s, 0.4)  # idle gap does not exhaust the budget
        for i in range(2, 4):
            now = 20 + i * 0.25
            self.assertIsNone(policy.observe_forward(s, motion(i), now, True, now))
        self.assertEqual(policy.observe_forward(s, motion(4), 21, True, 21), "confirmed")
        self.assertEqual(policy.attempts, 0)
        self.assertIsNone(policy.observe_forward(s, motion(5), 21.25, True, 21.25))


class ExplorePolicy(unittest.TestCase):
    def setUp(self):
        super().setUp()
        for name, value in (("_NAV", nav.Navigation()), ("FLOOR_MODE", "stay on wood"),
                            ("STEER", 60), ("BACK_S", 0.8), ("TURN_MAX", 0.5),
                            ("_EXPLORE_HALTED", False), ("CAM_BACKUP_S", 0.55),
                            ("_LAST_FLOOR", {"zones": None, "t": 0}),
                            ("_BLIND", {"since": None, "warned": False}), ("_CAMSIDE", [None]),
                            ("ARMS", Mock())):
            p = patch.object(explorer, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_ordinary_conflicts_commit_and_wheel_edge_overrides(self):
        close_right = hint(None, 65, 105)
        close_left = hint(100, 65, None)
        self.assertEqual(explorer._forward_advice(READY, 10, close_right)[1][0], "left")
        self.assertEqual(explorer._forward_advice(READY, 10.2, close_left)[1][0], "left")
        self.assertEqual(explorer._forward_advice(READY, 10.3, hint(edges=("left",)))[1][0], "right")
        self.assertEqual(explorer._forward_advice(READY, 11, close_right)[1][0], "left")

    def test_close_camera_and_sonar_override_commitment(self):
        explorer._NAV.choose_side("left", 10)
        self.assertEqual(explorer._forward_advice(READY, 10.1, hint(28))[1][0], "right")
        self.assertEqual(explorer._forward_advice(READY, 10.2, hint(center=28))[0], "cam_back")
        front = dict(READY, sonar_cm=23)
        self.assertIs(explorer._forward_advice(front, 10.25, hint())[0], front)
        moderate = dict(READY, sonar_cm=45)
        self.assertEqual(explorer._forward_advice(moderate, 10.3, hint(center=28))[0], "cam_back")
        self.assertEqual(explorer._forward_advice(READY, 10.4, hint(edges=("left", "right")))[0], "floor_back")

    def run_forward(self, read_motion, state, ticks=95, arc=None):
        """Sample actual policy ticks with no recovery attempt in progress."""
        explorer._NAV = nav.Navigation()
        explorer._NAV.forward = nav.MotionWindow("forward", 10)
        explorer._NAV.command = (110, 110)
        result = None
        with patch.object(explorer, "_STALL", dict(t=0.0, fwd=0.0, mark=None, sonar=None, frame=None)):
            for tick in range(1, ticks + 1):
                now = 10 + tick * 0.2
                result = explorer._track_forward(state, now, now, read_motion(tick), None, arc)
                if result:
                    return result, now - 10
        return result, ticks * 0.2

    def test_unknown_stale_and_repeated_dell_use_bounded_sonar_fallback(self):
        state = dict(READY, drive_sent=(110, 110))
        feeds = (
            lambda _: None,
            lambda tick: motion(tick, "unknown", 0),
            lambda tick: motion(tick, age=4),
            lambda _: motion(1),
        )
        with patch.object(explorer, "MOTION_STALL", True), patch.object(explorer, "_snap_frame", return_value=None), \
             patch.object(explorer, "motion_status") as head_flow:
            for read_motion in feeds:
                with self.subTest(feed=read_motion):
                    result, elapsed = self.run_forward(read_motion, state)
                    self.assertEqual(result, "unverified")
                    self.assertGreaterEqual(elapsed, explorer.STALL_S)
                    self.assertLess(elapsed, explorer.STALL_S + 3)
                    self.assertEqual(explorer._NAV.attempts, 0)
            head_flow.assert_not_called()

    def test_fresh_dell_motion_never_uses_head_fallback(self):
        state = dict(READY, drive_sent=(110, 110))
        with patch.object(explorer, "MOTION_STALL", True), patch.object(explorer, "_snap_frame") as head_frame:
            self.assertIsNone(self.run_forward(lambda i: motion(i), state)[0])
            self.assertEqual(self.run_forward(lambda i: motion(i, "stationary", 0), state)[0], "stall")
            head_frame.assert_not_called()

    def test_returning_dell_evidence_resets_the_slow_fallback_window(self):
        state = dict(READY, drive_sent=(110, 110))
        with patch.object(explorer, "MOTION_STALL", True), patch.object(explorer, "_snap_frame", return_value=None):
            read_motion = lambda tick: motion(tick) if tick == 44 else None
            self.assertIsNone(self.run_forward(read_motion, state, ticks=96)[0])

    def test_unknown_vision_and_no_sonar_echo_do_not_diagnose_a_stall(self):
        state = dict(READY, sonar_cm=999, drive_sent=(110, 110))
        with patch.object(explorer, "MOTION_STALL", True), patch.object(explorer, "_snap_frame", return_value=None):
            self.assertIsNone(self.run_forward(lambda i: motion(i, "unknown", 0), state)[0])

    def test_head_snapshot_comparison_can_trigger_fallback_without_sonar(self):
        state = dict(READY, sonar_cm=None, drive_sent=(110, 110))
        camera_arc = ("right", 0.6, "camera", 65)
        with patch.object(explorer, "MOTION_STALL", True), patch.object(explorer, "_snap_frame", return_value=object()), \
             patch.object(explorer, "_frame_moved", return_value=False) as head_comparison:
            result, _ = self.run_forward(lambda _: None, state, arc=camera_arc)
            self.assertEqual(result, "unverified")
            self.assertTrue(head_comparison.call_args.kwargs["check_quality"])

    def test_attempts_alternate_with_caps_and_no_announcements(self):
        with patch.object(explorer, "_cam_hint", return_value=hint()), \
             patch.object(explorer, "_run_nav_phase", return_value="unverified") as phase, \
             patch.object(nav, "MAX_ATTEMPTS", 3):
            explorer._navigate_recovery(READY, "camera")
            explorer._navigate_recovery(READY, "camera")
            with self.assertRaises(explorer.NavigationHalt):
                explorer._navigate_recovery(READY, "camera")
            with self.assertRaises(explorer.NavigationHalt):
                explorer._navigate_recovery(READY, "camera")
        calls = [call.args for call in phase.call_args_list]
        self.assertTrue(all(c[3] <= (explorer.CAM_BACKUP_S if c[0] == "reverse" else explorer.TURN_MAX)
                            for c in calls))
        turns = [c[0] for c in calls if c[0] != "reverse"]
        self.assertNotEqual(turns[0], turns[1])
        self.assertEqual(turns[0], turns[2])
        explorer.ARMS.cue.assert_not_called()

    def test_recovery_moves_then_confirms_forward_before_offering_interaction(self):
        class Clock:
            t = 10.0

            def time(self):
                return self.t

            def sleep(self, seconds):
                self.t += seconds

        clock = Clock()
        sent = (0, 0)

        def call(path, body, **_):
            nonlocal sent
            self.assertEqual(path, "/drive")
            sent = (body["l"], body["r"])
            return 200, {}

        def camera():
            direction = nav._drive_kind(sent)
            kind, forward, turn = {
                "forward": ("translation", 1, 0),
                "reverse": ("translation", -1, 0),
                "left": ("turning", 0, -1),
                "right": ("turning", 0, 1),
                None: ("stationary", 0, 0),
            }[direction]
            return dict(hint(), motion=motion(clock.t, kind, forward, turn, age=0.03))

        with patch.multiple(explorer, time=clock, state=lambda: dict(READY, drive_sent=sent),
                            call=call, _cam_hint=camera, note_drive=Mock(), TRIM_START=None):
            explorer._navigate_recovery(READY, "camera")
            self.assertTrue(explorer._NAV.maneuvers_observed)
            explorer.ARMS.cue.assert_not_called()
            explorer._drive_hold(110, 110, 1.5, None)
            self.assertEqual(explorer._NAV.attempts, 0)
            explorer.ARMS.cue.assert_called_once_with("recovered")

    def test_transport_error_aborts_without_creating_stall_evidence(self):
        with patch.multiple(explorer, state=Mock(return_value=READY), _cam_hint=Mock(return_value=hint()),
                            call=Mock(return_value=(0, {"error": "TimeoutError"}))):
            with self.assertRaisesRegex(explorer.NavigationHalt, "drive request unavailable"):
                explorer._drive_hold(110, 110, 0.5, None)
        self.assertEqual(explorer._NAV.attempts, 0)

    def test_halt_publishes_zero_and_uses_existing_idle_mode(self):
        with patch.multiple(explorer, INTELLIGENT_EXPLORE=True, _new_session=Mock(),
                            begin_trim_session=Mock(), end_trim_session=Mock(), state=Mock(return_value=READY),
                            cycle=Mock(side_effect=explorer.NavigationHalt("bounded attempts")),
                            call=Mock(return_value=(200, {}))):
            explorer.run_once()
            calls = explorer.call.call_args_list
            self.assertEqual(calls[0].args[0], "/drive")
            self.assertEqual((calls[0].args[1]["l"], calls[0].args[1]["r"]), (0, 0))
            self.assertEqual(calls[1].args, ("/mode", {"mode": "idle", "source": "explorer-recovery"}))
            self.assertTrue(explorer._EXPLORE_HALTED)
            explorer.ARMS.cue.assert_not_called()

    def test_stop_is_rechecked_during_recovery_without_idle_override(self):
        with patch.object(explorer, "state", return_value=dict(READY, state="ESTOP", mode="idle")), \
             patch.object(explorer, "call") as call:
            with self.assertRaises(explorer.Stop):
                explorer._run_nav_phase("reverse", -110, -110, 0.8)
            call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
