"""Threaded scale reader service with auto-reconnect and live diagnostics."""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from weighbridge.config import AppConfig
from weighbridge.hardware.simulator import SimulatorTransport
from weighbridge.hardware.transport import BaseTransport, SerialTransport, TcpTransport, TransportError
from weighbridge.parsers import BaseParser, ParsedReading, create_parser

logger = logging.getLogger("weighbridge.scale")


class ScaleReaderService:
    """Continuously reads indicator frames, parses weights, and auto-reconnects on failure."""

    def __init__(
        self,
        config: AppConfig,
        on_reading: Callable[[ParsedReading], None] | None = None,
        on_raw_line: Callable[[str, ParsedReading], None] | None = None,
        on_status: Callable[[bool, str], None] | None = None,
    ) -> None:
        self.config = config
        self.on_reading = on_reading
        self.on_raw_line = on_raw_line
        self.on_status = on_status

        self._parser: BaseParser = create_parser(config)
        self._simulator = SimulatorTransport(parser_style=config.parser_name)
        self._transport: BaseTransport = self._build_transport(config)

        self._running = False
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._connected = False
        self._status_message = "Stopped"

    @property
    def simulator(self) -> SimulatorTransport:
        return self._simulator

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def status_message(self) -> str:
        return self._status_message

    def _build_transport(self, cfg: AppConfig) -> BaseTransport:
        if cfg.transport_mode == "serial":
            return SerialTransport(
                port=cfg.serial_port,
                baud_rate=cfg.baud_rate,
                parity=cfg.parity,
                data_bits=cfg.data_bits,
                stop_bits=cfg.stop_bits,
                timeout=cfg.read_timeout_sec,
            )
        if cfg.transport_mode == "tcp":
            return TcpTransport(
                host=cfg.tcp_host,
                port=cfg.tcp_port,
                timeout=cfg.read_timeout_sec,
            )
        self._simulator.set_parser_style(cfg.parser_name)
        return self._simulator

    def apply_config(self, cfg: AppConfig) -> None:
        was_running = self._running
        if was_running:
            self.stop()
        with self._lock:
            self.config = cfg
            self._parser = create_parser(cfg)
            self._transport = self._build_transport(cfg)
        if was_running:
            self.start()

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
            self._thread = threading.Thread(target=self._run_loop, name="ScaleReaderThread", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._running = False
            try:
                self._transport.close()
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.5)
        self._emit_status(False, "Disconnected")

    def _emit_status(self, connected: bool, message: str) -> None:
        changed = (connected != self._connected) or (message != self._status_message)
        self._connected = connected
        self._status_message = message
        if changed and self.on_status:
            try:
                self.on_status(connected, message)
            except Exception:
                logger.exception("Error in on_status callback")

    def _run_loop(self) -> None:
        reconnect_delay = max(1.0, float(self.config.reconnect_interval_sec))
        while self._running:
            transport = self._transport
            if not transport.is_open():
                try:
                    transport.open()
                    self._emit_status(True, f"Connected: {transport.describe()}")
                except TransportError as exc:
                    self._emit_status(False, str(exc))
                    self._sleep_interruptible(reconnect_delay)
                    continue
                except Exception as exc:
                    self._emit_status(False, f"Connection error: {exc}")
                    self._sleep_interruptible(reconnect_delay)
                    continue

            try:
                raw_line = transport.read_line()
                if raw_line is None:
                    continue
                reading = self._parser.parse(raw_line)
                if self.on_raw_line:
                    self.on_raw_line(raw_line, reading)
                if reading.valid and self.on_reading:
                    self.on_reading(reading)
            except TransportError as exc:
                logger.warning("Scale transport disconnected: %s", exc)
                self._emit_status(False, f"Reconnecting... ({exc})")
                self._sleep_interruptible(reconnect_delay)
            except Exception:
                logger.exception("Unexpected error in scale reader loop")
                self._sleep_interruptible(0.5)

    def _sleep_interruptible(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while self._running and time.monotonic() < deadline:
            time.sleep(0.1)


def probe_connection_once(cfg: AppConfig, duration_sec: float = 2.0) -> tuple[bool, list[tuple[str, ParsedReading]], str]:
    """One-shot diagnostic probe used by the Settings 'Test Connection' dialog/widget."""
    parser = create_parser(cfg)
    samples: list[tuple[str, ParsedReading]] = []
    if cfg.transport_mode == "serial":
        transport: BaseTransport = SerialTransport(
            port=cfg.serial_port,
            baud_rate=cfg.baud_rate,
            parity=cfg.parity,
            data_bits=cfg.data_bits,
            stop_bits=cfg.stop_bits,
            timeout=0.4,
        )
    elif cfg.transport_mode == "tcp":
        transport = TcpTransport(host=cfg.tcp_host, port=cfg.tcp_port, timeout=0.4)
    else:
        transport = SimulatorTransport(parser_style=cfg.parser_name, emit_interval_sec=0.15)
        transport.set_target_weight(18450.0, immediate=False)

    try:
        transport.open()
        deadline = time.monotonic() + duration_sec
        while time.monotonic() < deadline and len(samples) < 8:
            line = transport.read_line()
            if line:
                samples.append((line, parser.parse(line)))
        return True, samples, f"Connected to {transport.describe()}"
    except Exception as exc:
        return False, samples, str(exc)
    finally:
        transport.close()
