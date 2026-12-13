"""Publish the wand's tilt as Home Assistant events.

When the "motion events" option is on, every IMU batch the wand streams (only
while Spell Tracking is active) is reduced to a gravity vector and a tilt, and
fired as a ``magic_caster_wand_motion`` event at a limited rate. This lets
dashboards, cards or automations use the wand as a tilt controller.

Tilt comes from the accelerometer only, so it does not drift; it is only
meaningful while the wand is held fairly still relative to gravity.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from datetime import datetime

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import EVENT_MOTION, MOTION_EVENT_MAX_RATE_HZ

#: Weight of the newest batch in the exponential smoothing of the gravity vector.
SMOOTHING = 0.5

#: A pause between batches longer than this (seconds) starts a fresh pose, so a
#: new tracking session or a reconnect does not blend in a stale one.
STALE_GAP = 1.0


def gravity_from_samples(samples: list[dict[str, float]]) -> tuple[float, float, float] | None:
    """Average a batch of IMU samples into a gravity vector in the wand frame.

    Uses the same axis mapping as the spell tracker: x along the wand, y to the
    side, z up out of the top face. Values are in g.
    """
    if not samples:
        return None
    n = len(samples)
    ax = sum(s["accel_y"] for s in samples) / n
    ay = sum(-s["accel_x"] for s in samples) / n
    az = sum(s["accel_z"] for s in samples) / n
    return ax, ay, az


def tilt_from_gravity(ax: float, ay: float, az: float) -> tuple[float, float]:
    """Return (pitch, roll) in degrees for a gravity vector in the wand frame."""
    pitch = math.degrees(math.atan2(ax, math.hypot(ay, az)))
    roll = math.degrees(math.atan2(ay, az))
    return pitch, roll


class MotionEventPublisher:
    """Turn IMU coordinator updates into rate-limited motion events."""

    def __init__(
        self,
        hass: HomeAssistant,
        address: str,
        imu_coordinator: DataUpdateCoordinator[list[dict[str, float]]],
        max_rate_hz: float = MOTION_EVENT_MAX_RATE_HZ,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize the publisher."""
        self._hass = hass
        self._address = address
        self._coordinator = imu_coordinator
        self._min_interval = 1.0 / max_rate_hz
        self._clock = clock
        self._last_fired: float | None = None
        self._gravity: tuple[float, float, float] | None = None
        self._last_batch: float | None = None
        self._cancel_trailing: CALLBACK_TYPE | None = None
        self._device_id: str | None = None

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Start listening; return a callback that stops it."""
        remove_listener = self._coordinator.async_add_listener(self._handle_update)

        @callback
        def _stop() -> None:
            remove_listener()
            self._clear_trailing()

        return _stop

    @callback
    def _clear_trailing(self) -> None:
        if self._cancel_trailing is not None:
            self._cancel_trailing()
            self._cancel_trailing = None

    def _lookup_device_id(self) -> str | None:
        if self._device_id is None:
            device = dr.async_get(self._hass).async_get_device(connections={(dr.CONNECTION_BLUETOOTH, self._address)})
            if device is not None:
                self._device_id = device.id
        return self._device_id

    @callback
    def _handle_update(self) -> None:
        gravity = gravity_from_samples(self._coordinator.data or [])
        if gravity is None:
            return
        now = self._clock()
        if self._last_batch is not None and now - self._last_batch > STALE_GAP:
            self._gravity = None
            self._last_fired = None
            self._clear_trailing()
        self._last_batch = now

        if self._gravity is None:
            self._gravity = gravity
        else:
            self._gravity = tuple(  # type: ignore[assignment]
                old + SMOOTHING * (new - old) for old, new in zip(self._gravity, gravity, strict=True)
            )

        if self._last_fired is not None and now - self._last_fired < self._min_interval:
            # Suppressed: make sure the latest pose still goes out once the interval ends.
            if self._cancel_trailing is None:
                delay = self._min_interval - (now - self._last_fired)
                self._cancel_trailing = async_call_later(self._hass, delay, self._fire_trailing)
            return
        self._fire(now)

    @callback
    def _fire_trailing(self, _now: datetime) -> None:
        self._cancel_trailing = None
        self._fire(self._clock())

    @callback
    def _fire(self, now: float) -> None:
        self._clear_trailing()
        self._last_fired = now
        if self._gravity is None:
            return

        ax, ay, az = self._gravity
        pitch, roll = tilt_from_gravity(ax, ay, az)
        self._hass.bus.async_fire(
            EVENT_MOTION,
            {
                "device_id": self._lookup_device_id(),
                "address": self._address,
                "pitch": round(pitch, 1),
                "roll": round(roll, 1),
                "gravity": [round(ax, 3), round(ay, 3), round(az, 3)],
            },
        )
