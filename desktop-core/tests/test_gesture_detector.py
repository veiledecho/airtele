import unittest

from airtele_core.gesture_detector import Gesture, GestureState, GestureStateMachine


class GestureStateMachineTests(unittest.TestCase):
    def test_palm_fist_palm_recognizes_grab_then_drop(self):
        events = []
        machine = GestureStateMachine(
            on_grab=lambda: events.append("grab"),
            on_drop=lambda: events.append("drop"),
            debounce_seconds=0.05,
            arm_seconds=0.3,
        )
        for instant in (0.0, 0.1, 0.2, 0.31, 0.4):
            machine.update(Gesture.OPEN_PALM, instant)
        self.assertEqual(machine.state, GestureState.ARMED)
        machine.update(Gesture.FIST, 0.5)
        machine.update(Gesture.FIST, 0.56)
        self.assertEqual(machine.state, GestureState.HOLDING)
        machine.update(Gesture.OPEN_PALM, 0.7)
        machine.update(Gesture.OPEN_PALM, 0.76)
        self.assertEqual(machine.state, GestureState.TRANSFERRING)
        self.assertEqual(events, ["grab", "drop"])

    def test_armed_state_expires_after_grab_window(self):
        machine = GestureStateMachine(
            debounce_seconds=0, arm_seconds=0.1, grab_window_seconds=1
        )
        machine.update(Gesture.OPEN_PALM, 0)
        machine.update(Gesture.OPEN_PALM, 0.11)
        machine.update(Gesture.OPEN_PALM, 0.22)
        self.assertEqual(machine.state, GestureState.ARMED)
        machine.update(Gesture.OTHER, 1.3)
        self.assertEqual(machine.state, GestureState.IDLE)

    def test_target_drop_does_not_require_a_local_grab_first(self):
        events = []
        machine = GestureStateMachine(
            on_drop=lambda: events.append("drop"),
            debounce_seconds=0.05,
        )
        machine.update(Gesture.FIST, 0)
        machine.update(Gesture.FIST, 0.06)
        machine.update(Gesture.OPEN_PALM, 0.2)
        machine.update(Gesture.OPEN_PALM, 0.26)
        self.assertEqual(events, ["drop"])
        self.assertEqual(machine.state, GestureState.TRANSFERRING)


if __name__ == "__main__":
    unittest.main()
