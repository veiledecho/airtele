"""Hand landmark classification and a debounced gesture state machine."""

from __future__ import annotations

import math
import time
from enum import Enum
from typing import Callable, Iterable, Sequence


class Gesture(str, Enum):
    OPEN_PALM = "OPEN_PALM"
    FIST = "FIST"
    OTHER = "OTHER"


class GestureState(str, Enum):
    IDLE = "IDLE"
    ARMED = "ARMED"
    HOLDING = "HOLDING"
    TRANSFERRING = "TRANSFERRING"


def _point(landmarks: Sequence[object], index: int) -> tuple[float, float, float]:
    item = landmarks[index]
    if isinstance(item, dict):
        return float(item["x"]), float(item["y"]), float(item.get("z", 0.0))
    return float(item.x), float(item.y), float(getattr(item, "z", 0.0))


def _distance(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return math.dist(a, b)


def is_open_palm(landmarks: Sequence[object]) -> bool:
    """Return whether four fingers are extended and the thumb is abducted."""
    if len(landmarks) < 21:
        return False
    wrist = _point(landmarks, 0)
    extended = 0
    for tip, pip in ((8, 6), (12, 10), (16, 14), (20, 18)):
        if _distance(_point(landmarks, tip), wrist) > _distance(
            _point(landmarks, pip), wrist
        ) * 1.12:
            extended += 1
    thumb_far = _distance(_point(landmarks, 4), _point(landmarks, 5)) > (
        _distance(_point(landmarks, 3), _point(landmarks, 5)) * 1.05
    )
    return extended >= 3 and thumb_far


def is_fist(landmarks: Sequence[object]) -> bool:
    """Return whether fingertips are folded close to the palm center."""
    if len(landmarks) < 21:
        return False
    palm = _point(landmarks, 9)
    folded = 0
    for tip, pip in ((8, 6), (12, 10), (16, 14), (20, 18)):
        if _distance(_point(landmarks, tip), palm) < _distance(
            _point(landmarks, pip), palm
        ) * 1.08:
            folded += 1
    thumb_folded = _distance(_point(landmarks, 4), palm) < _distance(
        _point(landmarks, 3), palm
    ) * 1.35
    return folded >= 3 and thumb_folded


def classify_hand(landmarks: Sequence[object]) -> Gesture:
    if is_open_palm(landmarks):
        return Gesture.OPEN_PALM
    if is_fist(landmarks):
        return Gesture.FIST
    return Gesture.OTHER


class GestureStateMachine:
    """Recognize palm→fist grabs and fist→palm drops from timestamped samples."""

    def __init__(
        self,
        on_grab: Callable[[], None] | None = None,
        on_drop: Callable[[], None] | None = None,
        on_state: Callable[[GestureState], None] | None = None,
        arm_seconds: float = 0.30,
        grab_window_seconds: float = 1.5,
        debounce_seconds: float = 0.08,
    ) -> None:
        self.on_grab = on_grab or (lambda: None)
        self.on_drop = on_drop or (lambda: None)
        self.on_state = on_state or (lambda _state: None)
        self.arm_seconds = arm_seconds
        self.grab_window_seconds = grab_window_seconds
        self.debounce_seconds = debounce_seconds
        self.state = GestureState.IDLE
        self._candidate = Gesture.OTHER
        self._candidate_since: float | None = None
        self._stable = Gesture.OTHER
        self._palm_since: float | None = None
        self._armed_at: float | None = None

    def _set_state(self, state: GestureState) -> None:
        if self.state != state:
            self.state = state
            self.on_state(state)

    def update(self, gesture: Gesture, now: float | None = None) -> GestureState:
        now = time.monotonic() if now is None else now
        previous_stable = self._stable
        stable_changed = False
        if gesture != self._candidate:
            self._candidate = gesture
            self._candidate_since = now
        elif self._candidate_since is not None and (
            now - self._candidate_since >= self.debounce_seconds
        ):
            stable_changed = self._stable != gesture
            self._stable = gesture

        if self._stable == Gesture.OPEN_PALM:
            if self._palm_since is None:
                self._palm_since = now
            if self.state == GestureState.IDLE and now - self._palm_since >= self.arm_seconds:
                self._armed_at = now
                self._set_state(GestureState.ARMED)
        else:
            self._palm_since = None

        if (
            self.state == GestureState.ARMED
            and self._stable == Gesture.FIST
            and self._armed_at is not None
            and now - self._armed_at <= self.grab_window_seconds
        ):
            self._set_state(GestureState.HOLDING)
            self.on_grab()
        elif (
            self.state == GestureState.ARMED
            and self._armed_at is not None
            and now - self._armed_at > self.grab_window_seconds
        ):
            self._armed_at = None
            self._set_state(GestureState.IDLE)
        elif (
            stable_changed
            and previous_stable == Gesture.FIST
            and self._stable == Gesture.OPEN_PALM
            and self.state in {GestureState.IDLE, GestureState.HOLDING}
        ):
            self._set_state(GestureState.TRANSFERRING)
            self.on_drop()
        elif self.state == GestureState.TRANSFERRING and self._stable != Gesture.OPEN_PALM:
            self._set_state(GestureState.IDLE)
        return self.state

    def finish_transfer(self) -> None:
        self._set_state(GestureState.IDLE)
        self._armed_at = None


def classify_hands(hands: Iterable[Sequence[object]]) -> Gesture:
    """Choose the strongest supported gesture from a detector's hand list."""
    gestures = [classify_hand(hand) for hand in hands]
    if Gesture.FIST in gestures:
        return Gesture.FIST
    if Gesture.OPEN_PALM in gestures:
        return Gesture.OPEN_PALM
    return Gesture.OTHER
