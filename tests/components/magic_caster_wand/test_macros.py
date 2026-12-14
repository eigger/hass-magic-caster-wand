"""Tests for the macro wire format."""

import struct
from unittest.mock import MagicMock, PropertyMock

import pytest

from custom_components.magic_caster_wand.common_ble.macros import (
    FLUSH_MESSAGE,
    MACROIDS,
    LedGroup,
    Macro,
    command_write_size,
    max_frame_size,
)
from custom_components.magic_caster_wand.mcw_ble.macros import get_spell_macro


def test_change_led_encoding():
    payload = Macro().add_led(LedGroup.MID_UPPER, 10, 20, 30, 800).to_bytes()

    assert payload[0] == MACROIDS.CONTROL
    assert payload[1] == MACROIDS.LIGHT_CONTROL_TRANSITION
    assert payload[2] == LedGroup.MID_UPPER
    assert payload[3:6] == bytes([10, 20, 30])
    assert struct.unpack("<H", payload[6:8])[0] == 800


def test_change_led_masks_out_of_range_channels():
    payload = Macro().add_led(LedGroup.TIP, 300, -1, 255, 0).to_bytes()

    assert payload[3:6] == bytes([300 & 0xFF, -1 & 0xFF, 255])


def test_led_hex_matches_rgb():
    assert (
        Macro().add_led_hex(LedGroup.TIP, "#FF8000", 500).to_bytes()
        == Macro().add_led(LedGroup.TIP, 255, 128, 0, 500).to_bytes()
    )


@pytest.mark.parametrize(
    ("build", "expected"),
    [
        (lambda m: m.add_clear(), bytes([MACROIDS.LIGHT_CONTROL_CLEAR_ALL])),
        (lambda m: m.add_wait(), bytes([MACROIDS.WAIT_BUSY])),
        (lambda m: m.add_loop(), bytes([MACROIDS.SET_LOOP])),
        (lambda m: m.add_delay(250), bytes([MACROIDS.DELAY]) + struct.pack("<H", 250)),
        (lambda m: m.add_buzz(100), bytes([MACROIDS.HAP_BUZZ]) + struct.pack("<H", 100)),
        (lambda m: m.add_set_loops(3), bytes([MACROIDS.SET_LOOPS, 3])),
    ],
)
def test_single_command_encoding(build, expected):
    assert build(Macro()).to_bytes() == bytes([MACROIDS.CONTROL]) + expected


def test_empty_macro_is_bare_control_opcode():
    assert Macro().to_bytes() == bytes([MACROIDS.CONTROL])


def test_commands_are_emitted_in_order():
    payload = Macro().add_set_loops(2).add_led(LedGroup.TIP, 1, 2, 3, 100).add_wait().add_clear().add_loop().to_bytes()

    assert payload == (
        bytes([MACROIDS.CONTROL])
        + bytes([MACROIDS.SET_LOOPS, 2])
        + bytes([MACROIDS.LIGHT_CONTROL_TRANSITION, LedGroup.TIP, 1, 2, 3])
        + struct.pack("<H", 100)
        + bytes([MACROIDS.WAIT_BUSY])
        + bytes([MACROIDS.LIGHT_CONTROL_CLEAR_ALL])
        + bytes([MACROIDS.SET_LOOP])
    )


def test_builders_are_chainable_on_one_instance():
    macro = Macro()
    assert macro.add_clear() is macro
    assert macro.add_wait() is macro
    assert len(macro.commands) == 2


def test_get_spell_macro_normalises_name():
    macro = get_spell_macro("Wingardium Leviosa")
    if macro is None:
        pytest.skip("spell not present in SPELL_MAP")

    assert get_spell_macro("wingardium-leviosa") is not None
    assert get_spell_macro("wingardium_leviosa") is not None


def test_get_spell_macro_unknown_returns_none():
    assert get_spell_macro("not a real spell") is None


@pytest.mark.parametrize(
    ("write_size", "expected"),
    [(20, 18), (244, 242), (None, 18), ("244", 18), (True, 18), (10, 18)],
)
def test_max_frame_size_falls_back_to_the_ble_minimum(write_size, expected):
    assert max_frame_size(write_size) == expected


def test_command_write_size_reads_the_characteristic():
    client = MagicMock()
    client.services.get_characteristic.return_value.max_write_without_response_size = 244

    assert command_write_size(client, "uuid") == 244
    client.services.get_characteristic.assert_called_once_with("uuid")


def test_command_write_size_is_unknown_without_the_characteristic():
    client = MagicMock()
    client.services.get_characteristic.return_value = None

    assert command_write_size(client, "uuid") is None


def test_command_write_size_is_unknown_when_services_fail():
    client = MagicMock()
    type(client).services = PropertyMock(side_effect=RuntimeError("not resolved"))

    assert command_write_size(client, "uuid") is None


def test_short_macro_is_one_frame_equal_to_to_bytes():
    macro = Macro().add_buzz(100).add_led(LedGroup.TIP, 1, 2, 3, 400)

    assert macro.to_frames(18) == [macro.to_bytes()]


def test_empty_macro_is_one_bare_frame():
    assert Macro().to_frames(18) == [bytes([MACROIDS.CONTROL])]


def test_long_macro_splits_between_commands_within_the_size():
    macro = Macro()
    for group in LedGroup:
        macro.add_led(group, 255, 0, 0, 800)
    macro.add_delay(500).add_clear()

    frames = macro.to_frames(18)

    assert len(frames) > 1
    assert all(len(frame) <= 18 for frame in frames)
    assert all(frame[0] == MACROIDS.CONTROL for frame in frames)
    # Joined back together the frames carry exactly the original commands.
    assert b"".join(frame[1:] for frame in frames) == macro.to_bytes()[1:]
    # Two 7-byte LED commands fit an 18-byte frame; a third does not.
    assert frames[0] == bytes([MACROIDS.CONTROL]) + macro.commands[0].to_bytes() + macro.commands[1].to_bytes()


def test_flush_message_is_the_flush_opcode():
    assert FLUSH_MESSAGE == bytes([MACROIDS.FLUSH])
