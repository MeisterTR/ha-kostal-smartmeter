import inspect
import logging
import time

from pymodbus.client import AsyncModbusTcpClient
from pymodbus.exceptions import ModbusException

from .modbus_map import SENSOR_DEFINITIONS

_LOGGER = logging.getLogger(__name__)

REGISTER_SIZE = {"uint16": 1, "int16": 1, "uint32": 2, "int32": 2, "uint64": 4}

# Modbus allows at most 125 registers per read request
MAX_BLOCK_WORDS = 125

# Modbus exception code: the device does not know the address. The KSEM
# answers so for registers its firmware lacks, and for the wallbox registers
# without a wallbox.
ILLEGAL_DATA_ADDRESS = 2
# Such a register is asked again after this time (firmware update, a wallbox
# added later, a refusal while the KSEM was starting)
UNSUPPORTED_RETRY_SECONDS = 3600


def group_register_blocks(sensor_defs, merge_contiguous=False):
    """Group addresses into blocks that are read in one request each.

    Only directly adjacent registers may share a block: the KSEM answers a
    request that touches an unspecified register with ILLEGAL_DATA_ADDRESS,
    and the decoder walks the block without gaps. (The old max_gap=2 variant
    skipped gaps when counting and shifted every value after one.)
    """
    blocks = []
    block = []
    last_end = None

    for addr in sorted(sensor_defs):
        reg_size = REGISTER_SIZE[sensor_defs[addr]["type"]]
        if (
            last_end is not None
            and merge_contiguous
            and addr == last_end + 1
            and sum(size for _, size in block) + reg_size <= MAX_BLOCK_WORDS
        ):
            block.append((addr, reg_size))
        else:
            if block:
                blocks.append(block)
            block = [(addr, reg_size)]
        last_end = addr + reg_size - 1
    if block:
        blocks.append(block)

    _LOGGER.debug("Modbus register blocks: %s", blocks)
    return blocks


def decode_registers(regs, dtype: str) -> int:
    """Decode big-endian (high word first) registers, as the KSEM sends them.

    Own decoder instead of pymodbus' convert_from_registers: its signature
    changed between pymodbus versions, and Home Assistant core decides which
    pymodbus version is installed.
    """
    value = 0
    for word in regs:
        value = (value << 16) | (word & 0xFFFF)
    if dtype.startswith("int"):
        bits = 16 * len(regs)
        if value & (1 << (bits - 1)):
            value -= 1 << bits
    return value


# Adjacent registers are read together: about 30 instead of about 90
# requests per cycle, and the values of one block are from the same moment.
# The KSEM documentation allows this ("Interface Description Modbus", 2.2);
# a block it refuses anyway is read value by value from then on.
BLOCKS = group_register_blocks(SENSOR_DEFINITIONS, merge_contiguous=True)


class KsemModbusClient:
    def __init__(self, host: str, port: int = 502, unit_id: int = 1):
        self.host = host
        self.port = port
        self.unit_id = unit_id
        self._client: AsyncModbusTcpClient | None = None
        self._unit_kwarg: str | None = None
        # Start addresses of merged blocks the KSEM refused: read value by
        # value from then on
        self._split: set[int] = set()
        # Registers the KSEM answered with ILLEGAL_DATA_ADDRESS on their own,
        # with the time of the refusal: skipped until UNSUPPORTED_RETRY_SECONDS
        # have passed
        self.unsupported: dict[int, float] = {}

    async def connect(self):
        if self._client and self._client.connected:
            return
        await self.disconnect()
        self._client = AsyncModbusTcpClient(self.host, port=self.port, timeout=5)
        if not await self._client.connect():
            self._client = None
            raise ConnectionError(f"Modbus TCP {self.host}:{self.port} not reachable")
        # pymodbus renamed the unit argument: unit (2.x) -> slave (3.x)
        # -> device_id (3.10+). Pick the one this version understands.
        params = inspect.signature(self._client.read_holding_registers).parameters
        self._unit_kwarg = next(
            (name for name in ("device_id", "slave", "unit") if name in params),
            None,
        )
        _LOGGER.debug(
            "Modbus TCP connected to %s:%s (unit %s via %s)",
            self.host,
            self.port,
            self.unit_id,
            self._unit_kwarg,
        )

    async def disconnect(self):
        if self._client:
            # close() is synchronous in pymodbus 3.x; the old "await close()"
            # raised a TypeError on unload
            res = self._client.close()
            if inspect.isawaitable(res):
                await res
            self._client = None
            _LOGGER.debug("Modbus TCP disconnected")

    async def _read_block(self, start: int, count: int):
        kwargs = {"count": count}
        if self._unit_kwarg:
            kwargs[self._unit_kwarg] = self.unit_id
        return await self._client.read_holding_registers(start, **kwargs)

    async def read_all(self) -> dict:
        """Read every mapped register.

        Raises ConnectionError when nothing could be read, so the coordinator
        marks the entities unavailable instead of showing them as unknown.
        """
        await self.connect()

        data: dict[int, float] = {}
        try:
            for block in BLOCKS:
                if all(self.is_unsupported(addr) for addr, _ in block):
                    continue
                if block[0][0] in self._split:
                    await self._read_single(data, block)
                elif not await self._read_into(data, block) and len(block) > 1:
                    _LOGGER.debug(
                        "Block %s refused, reading its values one by one",
                        block[0][0],
                    )
                    self._split.add(block[0][0])
                    await self._read_single(data, block)
        except (ModbusException, OSError) as err:  # connection lost: stop cycle
            _LOGGER.debug("Modbus read failed: %s", err)
            await self.disconnect()

        if not data:
            raise ConnectionError("No Modbus register could be read")
        _LOGGER.debug("Modbus data: %s", data)
        return data

    def is_unsupported(self, addr: int) -> bool:
        """Whether a register refused as unsupported is still to be skipped."""
        refused = self.unsupported.get(addr)
        return (
            refused is not None
            and time.monotonic() - refused < UNSUPPORTED_RETRY_SECONDS
        )

    async def _read_single(self, data: dict, block: list[tuple[int, int]]) -> None:
        """Read the values of a refused block one by one."""
        for item in block:
            if not self.is_unsupported(item[0]):
                await self._read_into(data, [item])

    async def _read_into(self, data: dict, block: list[tuple[int, int]]) -> bool:
        """Read one block into ``data``; False if the KSEM refused it.

        Connection errors propagate and end the cycle.
        """
        start = block[0][0]
        total_words = sum(size for _, size in block)
        result = await self._read_block(start, total_words)

        if result is None or result.isError():
            # Not supported (e.g. no wallbox, older firmware): skip it
            _LOGGER.debug(
                "Modbus error reading %s-%s: %s",
                start,
                start + total_words - 1,
                result,
            )
            if (
                len(block) == 1
                and getattr(result, "exception_code", None) == ILLEGAL_DATA_ADDRESS
            ):
                _LOGGER.debug(
                    "Register %s not supported, asked again in %s s",
                    start,
                    UNSUPPORTED_RETRY_SECONDS,
                )
                self.unsupported[start] = time.monotonic()
            return False

        registers = getattr(result, "registers", None) or []
        if len(registers) < total_words:
            _LOGGER.debug(
                "Too few registers (%s/%s) for block %s",
                len(registers),
                total_words,
                start,
            )
            return False

        offset = 0
        for addr, size in block:
            spec = SENSOR_DEFINITIONS[addr]
            val = decode_registers(registers[offset : offset + size], spec["type"])
            data[addr] = val * spec.get("scale", 1)
            self.unsupported.pop(addr, None)
            offset += size
        return True
