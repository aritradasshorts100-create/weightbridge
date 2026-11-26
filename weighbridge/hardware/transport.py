"""Hardware transport implementations for RS-232 serial and TCP/IP weighbridge indicators."""

from __future__ import annotations

from abc import ABC, abstractmethod
import logging
import socket
from typing import Any

import serial
import serial.tools.list_ports

logger = logging.getLogger("weighbridge.hardware")


PARITY_MAP: dict[str, str] = {
    "N": serial.PARITY_NONE,
    "E": serial.PARITY_EVEN,
    "O": serial.PARITY_ODD,
    "M": serial.PARITY_MARK,
    "S": serial.PARITY_SPACE,
}

STOPBITS_MAP: dict[float, float] = {
    1.0: serial.STOPBITS_ONE,
    1.5: serial.STOPBITS_ONE_POINT_FIVE,
    2.0: serial.STOPBITS_TWO,
}


class TransportError(OSError):
    """Raised when reading from or opening a hardware transport fails."""


class BaseTransport(ABC):
    """Abstract weighbridge line transport."""

    @abstractmethod
    def open(self) -> None:
        """Open connection to indicator."""

    @abstractmethod
    def close(self) -> None:
        """Close connection safely."""

    @abstractmethod
    def is_open(self) -> bool:
        """Whether the transport is currently connected."""

    @abstractmethod
    def read_line(self) -> str | None:
        """Read one line/frame, or return None on read timeout."""

    @abstractmethod
    def describe(self) -> str:
        """Human-readable transport description."""


class SerialTransport(BaseTransport):
    """RS-232 / USB-to-Serial COM port transport via pyserial."""

    def __init__(
        self,
        port: str,
        baud_rate: int = 9600,
        parity: str = "N",
        data_bits: int = 8,
        stop_bits: float = 1.0,
        timeout: float = 1.0,
    ) -> None:
        self.port = port
        self.baud_rate = int(baud_rate)
        self.parity = parity.upper()
        self.data_bits = int(data_bits)
        self.stop_bits = float(stop_bits)
        self.timeout = float(timeout)
        self._ser: serial.Serial | None = None

    @staticmethod
    def list_available_ports() -> list[tuple[str, str]]:
        """Return [(device, description), ...] for available Windows COM ports."""
        ports = []
        for p in sorted(serial.tools.list_ports.comports(), key=lambda x: x.device):
            desc = p.description or p.manufacturer or "Serial Port"
            ports.append((p.device, f"{p.device} - {desc}"))
        return ports

    def open(self) -> None:
        self.close()
        try:
            self._ser = serial.Serial(
                port=self.port,
                baudrate=self.baud_rate,
                parity=PARITY_MAP.get(self.parity, serial.PARITY_NONE),
                bytesize=serial.SEVENBITS if self.data_bits == 7 else serial.EIGHTBITS,
                stopbits=STOPBITS_MAP.get(self.stop_bits, serial.STOPBITS_ONE),
                timeout=self.timeout,
            )
            logger.info("Opened serial port %s (%d %d%s%s)", self.port, self.baud_rate, self.data_bits, self.parity, self.stop_bits)
        except Exception as exc:
            self._ser = None
            raise TransportError(f"Failed to open {self.port}: {exc}") from exc

    def close(self) -> None:
        if self._ser is not None:
            try:
                if self._ser.is_open:
                    self._ser.close()
            except Exception:
                pass
            finally:
                self._ser = None

    def is_open(self) -> bool:
        return self._ser is not None and bool(self._ser.is_open)

    def read_line(self) -> str | None:
        if not self.is_open() or self._ser is None:
            raise TransportError("Serial port is not open.")
        try:
            raw = self._ser.readline()
            if not raw:
                return None
            return raw.decode("ascii", errors="replace").strip("\r\n")
        except Exception as exc:
            self.close()
            raise TransportError(f"Serial read failed on {self.port}: {exc}") from exc

    def describe(self) -> str:
        return f"RS-232 {self.port} ({self.baud_rate} {self.data_bits}{self.parity}{self.stop_bits})"


class TcpTransport(BaseTransport):
    """TCP/IP Ethernet-to-Serial converter transport."""

    def __init__(self, host: str, port: int = 4001, timeout: float = 1.0) -> None:
        self.host = host.strip()
        self.port = int(port)
        self.timeout = float(timeout)
        self._sock: socket.socket | None = None
        self._buffer = bytearray()

    def open(self) -> None:
        self.close()
        try:
            sock = socket.create_connection((self.host, self.port), timeout=max(2.0, self.timeout))
            sock.settimeout(self.timeout)
            self._sock = sock
            self._buffer.clear()
            logger.info("Connected to TCP weighbridge %s:%d", self.host, self.port)
        except Exception as exc:
            self._sock = None
            raise TransportError(f"Failed to connect to {self.host}:{self.port}: {exc}") from exc

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            finally:
                self._sock = None
                self._buffer.clear()

    def is_open(self) -> bool:
        return self._sock is not None

    def read_line(self) -> str | None:
        if self._sock is None:
            raise TransportError("TCP socket is not connected.")

        while True:
            for sep in (b"\n", b"\r", b"\x03"):
                idx = self._buffer.find(sep)
                if idx != -1:
                    frame = bytes(self._buffer[: idx + 1])
                    del self._buffer[: idx + 1]
                    text = frame.decode("ascii", errors="replace").strip("\r\n")
                    if text:
                        return text
            try:
                chunk = self._sock.recv(1024)
            except socket.timeout:
                return None
            except Exception as exc:
                self.close()
                raise TransportError(f"TCP read failed ({self.host}:{self.port}): {exc}") from exc

            if not chunk:
                self.close()
                raise TransportError(f"TCP remote closed connection ({self.host}:{self.port}).")
            self._buffer.extend(chunk)
            if len(self._buffer) > 8192:
                self._buffer.clear()

    def describe(self) -> str:
        return f"TCP/IP {self.host}:{self.port}"
