"""Tests for the opt-in wand motion events."""

import logging
import math
from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.magic_caster_wand.const import EVENT_MOTION
from custom_components.magic_caster_wand.motion import (
    MotionEventPublisher,
    gravity_from_samples,
    tilt_from_gravity,
)

_LOGGER = logging.getLogger(__name__)


def _sample(ax: float, ay: float, az: float) -> dict[str, float]:
    """Build a raw IMU sample whose wand-frame gravity is (ax, ay, az)."""
    # Inverse of the tracker mapping: ax = accel_y, ay = -accel_x, az = accel_z.
    return {"accel_x": -ay, "accel_y": ax, "accel_z": az, "gyro_x": 0.0, "gyro_y": 0.0, "gyro_z": 0.0}


def test_gravity_averages_batch_in_wand_frame() -> None:
    assert gravity_from_samples([]) is None
    gravity = gravity_from_samples([_sample(0.0, 0.0, 1.0), _sample(0.2, 0.0, 1.0)])
    assert gravity == pytest.approx((0.1, 0.0, 1.0))


@pytest.mark.parametrize(
    ("gravity", "pitch", "roll"),
    [
        ((0.0, 0.0, 1.0), 0.0, 0.0),  # lying flat
        ((1.0, 0.0, 0.0), 90.0, 0.0),  # tip straight up
        ((-1.0, 0.0, 0.0), -90.0, 0.0),  # tip straight down
        ((0.0, 1.0, 0.0), 0.0, 90.0),  # rolled onto its side
        ((math.sin(math.radians(30)), 0.0, math.cos(math.radians(30))), 30.0, 0.0),
    ],
)
def test_tilt_from_gravity(gravity: tuple[float, float, float], pitch: float, roll: float) -> None:
    assert tilt_from_gravity(*gravity) == pytest.approx((pitch, roll), abs=1e-6)


async def test_publisher_fires_rate_limited_events(hass: HomeAssistant) -> None:
    coordinator: DataUpdateCoordinator[list[dict[str, float]]] = DataUpdateCoordinator(
        hass, _LOGGER, config_entry=None, name="imu_test"
    )
    now = [0.0]
    publisher = MotionEventPublisher(hass, "AA:BB:CC:DD:EE:FF", coordinator, max_rate_hz=10, clock=lambda: now[0])
    events = []
    hass.bus.async_listen(EVENT_MOTION, events.append)
    stop = publisher.async_start()

    coordinator.async_set_updated_data([_sample(0.0, 0.0, 1.0)])
    now[0] = 0.05  # within the 100 ms interval: suppressed
    coordinator.async_set_updated_data([_sample(1.0, 0.0, 0.0)])
    now[0] = 0.2
    coordinator.async_set_updated_data([_sample(1.0, 0.0, 0.0)])
    await hass.async_block_till_done()

    assert len(events) == 2
    first, second = events[0].data, events[1].data
    assert first["address"] == "AA:BB:CC:DD:EE:FF"
    assert first["pitch"] == 0.0 and first["roll"] == 0.0
    # Smoothed towards tip-up, so pitch rises but has not reached 90 yet.
    assert 0.0 < second["pitch"] < 90.0
    assert len(second["gravity"]) == 3

    stop()
    now[0] = 1.0
    coordinator.async_set_updated_data([_sample(0.0, 0.0, 1.0)])
    await hass.async_block_till_done()
    assert len(events) == 2


async def test_publisher_ignores_empty_batches(hass: HomeAssistant) -> None:
    coordinator: DataUpdateCoordinator[list[dict[str, float]]] = DataUpdateCoordinator(
        hass, _LOGGER, config_entry=None, name="imu_test"
    )
    publisher = MotionEventPublisher(hass, "AA:BB:CC:DD:EE:FF", coordinator)
    events = []
    hass.bus.async_listen(EVENT_MOTION, events.append)
    stop = publisher.async_start()

    coordinator.async_set_updated_data([])
    await hass.async_block_till_done()
    assert events == []
    stop()


async def test_publisher_resets_smoothing_after_a_pause(hass: HomeAssistant) -> None:
    coordinator: DataUpdateCoordinator[list[dict[str, float]]] = DataUpdateCoordinator(
        hass, _LOGGER, config_entry=None, name="imu_test"
    )
    now = [0.0]
    publisher = MotionEventPublisher(hass, "AA:BB:CC:DD:EE:FF", coordinator, max_rate_hz=10, clock=lambda: now[0])
    events = []
    hass.bus.async_listen(EVENT_MOTION, events.append)
    stop = publisher.async_start()

    coordinator.async_set_updated_data([_sample(0.0, 0.0, 1.0)])
    now[0] = 10.0  # a new tracking session, long after the previous batch
    coordinator.async_set_updated_data([_sample(1.0, 0.0, 0.0)])
    await hass.async_block_till_done()

    assert len(events) == 2
    assert events[1].data["pitch"] == 90.0  # not blended with the stale flat pose
    stop()


async def test_publisher_fires_trailing_pose(hass: HomeAssistant) -> None:
    coordinator: DataUpdateCoordinator[list[dict[str, float]]] = DataUpdateCoordinator(
        hass, _LOGGER, config_entry=None, name="imu_test"
    )
    now = [0.0]
    publisher = MotionEventPublisher(hass, "AA:BB:CC:DD:EE:FF", coordinator, max_rate_hz=10, clock=lambda: now[0])
    events = []
    hass.bus.async_listen(EVENT_MOTION, events.append)
    stop = publisher.async_start()

    coordinator.async_set_updated_data([_sample(0.0, 0.0, 1.0)])
    now[0] = 0.05  # suppressed, and the stream stops here
    coordinator.async_set_updated_data([_sample(1.0, 0.0, 0.0)])
    await hass.async_block_till_done()
    assert len(events) == 1

    now[0] = 0.1
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=1))
    await hass.async_block_till_done()
    assert len(events) == 2
    assert 0.0 < events[1].data["pitch"] < 90.0

    # No further trailing events once it has fired.
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=2))
    await hass.async_block_till_done()
    assert len(events) == 2
    stop()


async def test_stop_cancels_pending_trailing_pose(hass: HomeAssistant) -> None:
    coordinator: DataUpdateCoordinator[list[dict[str, float]]] = DataUpdateCoordinator(
        hass, _LOGGER, config_entry=None, name="imu_test"
    )
    now = [0.0]
    publisher = MotionEventPublisher(hass, "AA:BB:CC:DD:EE:FF", coordinator, max_rate_hz=10, clock=lambda: now[0])
    events = []
    hass.bus.async_listen(EVENT_MOTION, events.append)
    stop = publisher.async_start()

    coordinator.async_set_updated_data([_sample(0.0, 0.0, 1.0)])
    now[0] = 0.05
    coordinator.async_set_updated_data([_sample(1.0, 0.0, 0.0)])
    stop()

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=1))
    await hass.async_block_till_done()
    assert len(events) == 1
