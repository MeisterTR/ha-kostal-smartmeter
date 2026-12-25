"""Modbus client, register grouping and decoder."""

from __future__ import annotations

import itertools
from typing import Any, ClassVar
from unittest.mock import patch

import pytest
from pymodbus.exceptions import ConnectionException, ModbusIOException

from custom_components.ksem import modbus_helper
from custom_components.ksem.modbus_helper import (
    BLOCKS,
    KsemModbusClient,
    decode_registers,
    group_register_blocks,
)
from custom_components.ksem.modbus_map import SENSOR_DEFINITIONS


@pytest.mark.parametrize(
    ("regs", "dtype", "value"),
    [
        ([0x0001], "uint16", 1),
        ([0xFFFF], "uint16", 65535),
        ([0xFFFF], "int16", -1),
        ([0x8000], "int16", -32768),
        ([0x7FFF], "int16", 32767),
        ([0x0001, 0x0000], "uint32", 65536),
        ([0x0000, 0x0001], "uint32", 1),
        ([0xFFFF, 0xFFFE], "int32", -2),
        ([0x8000, 0x0000], "int32", -(2**31)),
        ([0x7FFF, 0xFFFF], "int32", 2**31 - 1),
        ([0xFFFF, 0xFFFF], "uint32", 2**32 - 1),
        ([0x0001, 0x0002, 0x0003, 0x0004], "uint64", 0x0001000200030004),
        ([0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF], "uint64", 2**64 - 1),
        ([0x1_FFFF], "uint16", 0xFFFF),  # only the low 16 bits of a word count
    ],
)
def test_decode_registers(regs: list[int], dtype: str, value: int) -> None:
    assert decode_registers(regs, dtype) == value


def test_group_one_request_per_register() -> None:
    defs = {
        0: {"type": "uint32"},
        2: {"type": "uint32"},
        10: {"type": "uint16"},
        11: {"type": "uint64"},
    }
    assert group_register_blocks(defs) == [[(0, 2)], [(2, 2)], [(10, 1)], [(11, 4)]]


def test_group_merge_contiguous() -> None:
    defs = {
        0: {"type": "uint32"},
        2: {"type": "int32"},
        5: {"type": "uint16"},
        6: {"type": "int16"},
        7: {"type": "uint64"},
        12: {"type": "uint16"},
    }
    assert group_register_blocks(defs, merge_contiguous=True) == [
        [(0, 2), (2, 2)],
        [(5, 1), (6, 1), (7, 4)],
        [(12, 1)],
    ]
    assert group_register_blocks({}, merge_contiguous=True) == []


def test_group_max_block_size() -> None:
    defs = {addr: {"type": "uint64"} for addr in range(0, 4 * 40, 4)}
    blocks = group_register_blocks(defs, merge_contiguous=True)
    assert [sum(size for _, size in b) for b in blocks] == [124, 36]


def test_register_map_consistent() -> None:
    """Adjacent registers share a request, no two registers overlap."""
    assert [a for block in BLOCKS for a, _ in block] == sorted(SENSOR_DEFINITIONS)
    assert len(BLOCKS) < len(SENSOR_DEFINITIONS) / 3
    for block in BLOCKS:
        for (addr, size), (nxt, _) in itertools.pairwise(block):
            assert nxt == addr + size  # no gap inside a request
        assert sum(size for _, size in block) <= modbus_helper.MAX_BLOCK_WORDS
    ends: list[tuple[int, int]] = []
    for addr, spec in sorted(SENSOR_DEFINITIONS.items()):
        size = modbus_helper.REGISTER_SIZE[spec["type"]]
        ends.append((addr, addr + size - 1))
    for (_, end), (start, _) in itertools.pairwise(ends):
        assert start > end


class FakeResult:
    def __init__(
        self,
        registers: list[int] | None,
        error: bool = False,
        exception_code: int | None = None,
    ) -> None:
        self.registers = registers
        self._error = error or exception_code is not None
        if exception_code is not None:
            self.exception_code = exception_code

    def isError(self) -> bool:
        return self._error


class FakeModbusClient:
    """pymodbus 3.10+ style client (``device_id``), registers by address."""

    instances: ClassVar[list[FakeModbusClient]] = []

    def __init__(self, host: str, port: int | None = None, timeout=None) -> None:
        self.host, self.port, self.timeout = host, port, timeout
        self.connected = False
        self.connect_ok = True
        self.closed = 0
        self.reads: list[tuple[int, dict]] = []
        self.answers: dict[int, Any] = {}
        FakeModbusClient.instances.append(self)

    async def connect(self) -> bool:
        self.connected = self.connect_ok
        return self.connect_ok

    def close(self) -> None:
        self.closed += 1
        self.connected = False

    async def read_holding_registers(
        self, address: int, *, count: int = 1, device_id: int | None = None
    ) -> FakeResult:
        self.reads.append((address, {"count": count, "device_id": device_id}))
        answer = self.answers.get(address, FakeResult([0] * count))
        if isinstance(answer, BaseException):
            raise answer
        return answer


class SlaveClient(FakeModbusClient):
    async def read_holding_registers(self, address, *, count=1, slave=None):  # type: ignore[override]
        self.reads.append((address, {"count": count, "slave": slave}))
        return FakeResult([0] * count)


class UnitClient(FakeModbusClient):
    async def read_holding_registers(self, address, *, count=1, unit=None):  # type: ignore[override]
        self.reads.append((address, {"count": count, "unit": unit}))
        return FakeResult([0] * count)


class NoUnitClient(FakeModbusClient):
    async def read_holding_registers(self, address, *, count=1):  # type: ignore[override]
        self.reads.append((address, {"count": count}))
        return FakeResult([0] * count)


class AsyncCloseClient(FakeModbusClient):
    async def close(self) -> None:  # type: ignore[override]
        self.closed += 1
        self.connected = False


SMALL_MAP = {
    0: {"name": "a", "type": "uint32", "scale": 0.1},
    2: {"name": "b", "type": "int32"},
    4: {"name": "c", "type": "uint16", "scale": 10},
}


@pytest.fixture
def fake(request) -> type[FakeModbusClient]:
    cls = getattr(request, "param", FakeModbusClient)
    FakeModbusClient.instances.clear()
    with (
        patch.object(modbus_helper, "AsyncModbusTcpClient", cls),
        patch.object(modbus_helper, "SENSOR_DEFINITIONS", SMALL_MAP),
        patch.object(modbus_helper, "BLOCKS", group_register_blocks(SMALL_MAP)),
    ):
        yield cls


async def test_read_all(fake) -> None:
    client = KsemModbusClient("10.0.0.60")
    await client.connect()
    raw = FakeModbusClient.instances[0]
    raw.answers = {
        0: FakeResult([0x0000, 12345]),
        2: FakeResult([0xFFFF, 0xFF9C]),
        4: FakeResult([7]),
    }
    data = await client.read_all()
    assert data == pytest.approx({0: 1234.5, 2: -100, 4: 70})
    assert raw.host == "10.0.0.60"
    assert raw.port == 502
    assert raw.timeout == 5
    assert raw.reads == [
        (0, {"count": 2, "device_id": 1}),
        (2, {"count": 2, "device_id": 1}),
        (4, {"count": 1, "device_id": 1}),
    ]
    # still connected: no second client for the next cycle
    await client.read_all()
    assert len(FakeModbusClient.instances) == 1


@pytest.mark.parametrize(
    ("fake", "kwarg"),
    [(SlaveClient, "slave"), (UnitClient, "unit"), (NoUnitClient, None)],
    indirect=["fake"],
)
async def test_unit_argument_per_pymodbus_version(fake, kwarg: str | None) -> None:
    client = KsemModbusClient("h", unit_id=3)
    await client.read_all()
    _, kwargs = FakeModbusClient.instances[0].reads[0]
    if kwarg:
        assert kwargs[kwarg] == 3
    else:
        assert kwargs == {"count": 2}


async def test_port(fake) -> None:
    client = KsemModbusClient("h", port=1502)
    await client.connect()
    assert FakeModbusClient.instances[0].port == 1502


async def test_merged_block_decoded(fake) -> None:
    """With merge_contiguous every value is taken from its own offset."""
    client = KsemModbusClient("h")
    await client.connect()
    raw = FakeModbusClient.instances[0]
    raw.answers = {0: FakeResult([0, 10, 0xFFFF, 0xFFFE, 3])}
    with patch.object(
        modbus_helper,
        "BLOCKS",
        group_register_blocks(SMALL_MAP, merge_contiguous=True),
    ):
        data = await client.read_all()
    assert data == pytest.approx({0: 1.0, 2: -2, 4: 30})
    assert raw.reads == [(0, {"count": 5, "device_id": 1})]


async def test_refused_block_read_one_by_one(fake) -> None:
    """A merged block the KSEM refuses is read value by value from then on."""
    client = KsemModbusClient("h")
    await client.connect()
    raw = FakeModbusClient.instances[0]
    raw.answers = {
        0: FakeResult([0, 10]),  # merged request at 0 shares its address
        2: FakeResult(None, error=True),  # value 2 not supported
        4: FakeResult([3]),
    }
    merged = group_register_blocks(SMALL_MAP, merge_contiguous=True)
    with patch.object(modbus_helper, "BLOCKS", merged):
        # First request (0, count 5) gets the two-register answer: too short
        assert await client.read_all() == pytest.approx({0: 1.0, 4: 30})
        assert [(a, k["count"]) for a, k in raw.reads] == [
            (0, 5),
            (0, 2),
            (2, 2),
            (4, 1),
        ]
        raw.reads.clear()
        await client.read_all()
    assert [(a, k["count"]) for a, k in raw.reads] == [(0, 2), (2, 2), (4, 1)]


async def test_single_value_block_not_split(fake) -> None:
    """A refused block of one value is only skipped."""
    client = KsemModbusClient("h")
    await client.connect()
    FakeModbusClient.instances[0].answers = {2: FakeResult(None, error=True)}
    await client.read_all()
    assert client._split == set()


async def test_illegal_address_not_asked_again(fake, freezer) -> None:
    """A register refused with ILLEGAL_DATA_ADDRESS is skipped for an hour.

    On a KSEM G2 41168/41169 were refused every 10 s.
    """
    client = KsemModbusClient("h")
    await client.connect()
    raw = FakeModbusClient.instances[0]
    raw.answers = {2: FakeResult(None, exception_code=2)}
    assert await client.read_all() == {0: 0, 4: 0}
    assert client.is_unsupported(2)
    assert not client.is_unsupported(0)
    raw.reads.clear()
    await client.read_all()
    assert [a for a, _ in raw.reads] == [0, 4]
    # asked again after an hour; an answer makes it supported again
    freezer.tick(modbus_helper.UNSUPPORTED_RETRY_SECONDS + 1)
    assert not client.is_unsupported(2)
    raw.answers = {}
    raw.reads.clear()
    assert await client.read_all() == {0: 0, 2: 0, 4: 0}
    assert [a for a, _ in raw.reads] == [0, 2, 4]
    assert client.unsupported == {}


async def test_illegal_address_in_merged_block(fake) -> None:
    """Values of a refused merged block are dropped one by one."""
    client = KsemModbusClient("h")
    await client.connect()
    raw = FakeModbusClient.instances[0]
    raw.answers = {
        0: FakeResult(None, exception_code=2),
        2: FakeResult(None, exception_code=2),
        4: FakeResult([3]),
    }
    merged = group_register_blocks(SMALL_MAP, merge_contiguous=True)
    with patch.object(modbus_helper, "BLOCKS", merged):
        assert await client.read_all() == {4: 30}
        # the merged request at 0 is refused too, but only singles count
        assert set(client.unsupported) == {0, 2}
        raw.reads.clear()
        await client.read_all()
    assert [a for a, _ in raw.reads] == [4]


@pytest.mark.parametrize("code", [None, 4])
async def test_other_errors_asked_again(fake, code: int | None) -> None:
    """Only ILLEGAL_DATA_ADDRESS marks a register unsupported."""
    client = KsemModbusClient("h")
    await client.connect()
    raw = FakeModbusClient.instances[0]
    raw.answers = {2: FakeResult(None, error=True, exception_code=code)}
    await client.read_all()
    assert client.unsupported == {}
    raw.reads.clear()
    await client.read_all()
    assert [a for a, _ in raw.reads] == [0, 2, 4]


async def test_no_result_skipped(fake) -> None:
    client = KsemModbusClient("h")
    await client.connect()
    FakeModbusClient.instances[0].answers = {0: None, 4: FakeResult([1])}
    assert await client.read_all() == {2: 0, 4: 10}


async def test_connect_failure(fake) -> None:
    client = KsemModbusClient("h")

    async def _refuse(self) -> bool:
        return False

    with (
        patch.object(fake, "connect", _refuse),
        pytest.raises(ConnectionError),
    ):
        await client.read_all()
    assert client._client is None


async def test_refused_and_short_blocks_skipped(fake) -> None:
    client = KsemModbusClient("h")
    await client.connect()
    raw = FakeModbusClient.instances[0]
    raw.answers = {
        0: FakeResult(None, error=True),
        2: FakeResult([1]),  # too short for int32
        4: FakeResult([2]),
    }
    assert await client.read_all() == {4: 20}


async def test_lost_connection_stops_cycle(fake) -> None:
    client = KsemModbusClient("h")
    await client.connect()
    raw = FakeModbusClient.instances[0]
    raw.answers = {0: FakeResult([0, 10]), 2: ConnectionException("gone")}
    assert await client.read_all() == pytest.approx({0: 1.0})
    assert [r[0] for r in raw.reads] == [0, 2]  # 4 not tried anymore
    assert raw.closed == 1
    assert client._client is None

    # next cycle reconnects
    await client.read_all()
    assert len(FakeModbusClient.instances) == 2


@pytest.mark.parametrize(
    "error", [ModbusIOException("timeout"), OSError("reset"), TimeoutError()]
)
async def test_nothing_read_raises(fake, error: Exception) -> None:
    client = KsemModbusClient("h")
    await client.connect()
    FakeModbusClient.instances[0].answers = {0: error}
    with pytest.raises(ConnectionError):
        await client.read_all()


async def test_all_refused_raises(fake) -> None:
    client = KsemModbusClient("h")
    await client.connect()
    FakeModbusClient.instances[0].answers = {
        a: FakeResult(None, error=True) for a in SMALL_MAP
    }
    with pytest.raises(ConnectionError):
        await client.read_all()


async def test_reconnect_when_dropped(fake) -> None:
    client = KsemModbusClient("h")
    await client.connect()
    FakeModbusClient.instances[0].connected = False
    await client.connect()
    assert len(FakeModbusClient.instances) == 2
    assert FakeModbusClient.instances[0].closed == 1


@pytest.mark.parametrize("fake", [AsyncCloseClient], indirect=True)
async def test_disconnect_async_close(fake) -> None:
    client = KsemModbusClient("h")
    await client.connect()
    await client.disconnect()
    assert FakeModbusClient.instances[0].closed == 1
    await client.disconnect()  # nothing to close anymore
    assert FakeModbusClient.instances[0].closed == 1


async def test_disconnect_sync_close(fake) -> None:
    client = KsemModbusClient("h")
    await client.connect()
    await client.disconnect()
    assert FakeModbusClient.instances[0].closed == 1
    assert client._client is None
