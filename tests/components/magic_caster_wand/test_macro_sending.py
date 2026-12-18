"""Tests for how the wand and box clients write a macro."""

import asyncio
from unittest.mock import MagicMock

import pytest

from custom_components.magic_caster_wand.common_ble.macros import (
    FLUSH_MESSAGE,
    MACROIDS,
    LedGroup,
    Macro,
    max_frame_size,
)
from custom_components.magic_caster_wand.mcb_ble.mcb import McbClient, box_macro
from custom_components.magic_caster_wand.mcw_ble.mcw import McwClient

CLIENTS = pytest.mark.parametrize("client_cls", [McwClient, McbClient], ids=["wand", "box"])


def _client(client_cls, write_size=None):
    transport = MagicMock()
    transport.services.get_characteristic.return_value.max_write_without_response_size = write_size
    client = client_cls(transport)
    sent = []

    async def record(packet, timeout=5.0):
        sent.append(bytes(packet))

    client.write_command = record
    return client, sent


def _as_sent(client_cls, macro: Macro) -> Macro:
    """The macro the client puts on the wire: the box drops what it cannot run."""
    return box_macro(macro) if client_cls is McbClient else macro


def _long_macro() -> Macro:
    macro = Macro()
    for _ in range(3):
        for group in LedGroup:
            macro.add_led(group, 255, 0, 0, 800)
        macro.add_delay(300)
    return macro


@CLIENTS
def test_flush_is_written_before_the_macro(client_cls):
    client, sent = _client(client_cls, write_size=244)
    macro = Macro().add_buzz(150).add_led(LedGroup.TIP, 255, 255, 255, 2000)

    asyncio.run(client.send_macro(macro))

    assert sent == [FLUSH_MESSAGE, _as_sent(client_cls, macro).to_bytes()]


@CLIENTS
@pytest.mark.parametrize("write_size", [20, 61, 244])
def test_long_macro_is_split_to_fit_the_write_size(client_cls, write_size):
    client, sent = _client(client_cls, write_size=write_size)
    macro = _long_macro()

    asyncio.run(client.send_macro(macro))

    assert sent[0] == FLUSH_MESSAGE
    frames = sent[1:]
    assert frames == _as_sent(client_cls, macro).to_frames(max_frame_size(write_size))
    assert all(len(frame) <= max_frame_size(write_size) for frame in frames)
    assert all(frame[0] == MACROIDS.CONTROL for frame in frames)


@CLIENTS
def test_unknown_write_size_uses_the_ble_minimum(client_cls):
    client, sent = _client(client_cls)
    client.client.services.get_characteristic.side_effect = RuntimeError("services not resolved")

    asyncio.run(client.send_macro(_long_macro()))

    assert len(sent) > 2
    assert all(len(frame) <= max_frame_size(None) for frame in sent[1:])


@CLIENTS
def test_concurrent_macros_do_not_interleave(client_cls):
    client, sent = _client(client_cls, write_size=20)
    first = _long_macro()
    second = Macro().add_led(LedGroup.TIP, 0, 0, 255, 100)

    async def record(packet, timeout=5.0):
        sent.append(bytes(packet))
        await asyncio.sleep(0)  # give the other macro a chance to cut in

    client.write_command = record

    async def scenario():
        await asyncio.gather(client.send_macro(first), client.send_macro(second))

    asyncio.run(scenario())

    first_frames = _as_sent(client_cls, first).to_frames(max_frame_size(None))
    second_bytes = _as_sent(client_cls, second).to_bytes()
    assert len(first_frames) > 1  # the second macro had a gap to cut into
    assert sent == [FLUSH_MESSAGE, *first_frames, FLUSH_MESSAGE, second_bytes]
