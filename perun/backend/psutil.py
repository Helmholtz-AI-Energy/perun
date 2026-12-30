"""Backend based on psutil."""

import logging
from collections.abc import Callable
from typing import Generic, TypeVar

import numpy as np
import psutil

from perun.backend.backend import Backend
from perun.data_model.measurement_type import Magnitude, MetricMetaData, Number, Unit
from perun.data_model.sensor import DeviceType, Sensor

log = logging.getLogger(__name__)

T = TypeVar("T")


class _Snapshot(Generic[T]):
    """Result of one psutil call, shared by all sensors of a metric family.

    The sampling loop reads every sensor once per sample, so a sensor reading the
    snapshot a second time marks the start of the next sample and triggers a new
    fetch. This calls psutil once per sample, whichever sensors are read and in
    whatever order.

    Parameters
    ----------
    fetch : Callable[[], T]
        Psutil call returning the values of the whole family.
    """

    def __init__(self, fetch: Callable[[], T]) -> None:
        self._fetch = fetch
        self._value: T
        self._readers: set[str] = set()

    def read(self, sensor_id: str) -> T:
        """Return the snapshot of the current sample.

        Parameters
        ----------
        sensor_id : str
            Id of the reading sensor.

        Returns
        -------
        T
            Values of the whole family.
        """
        if not self._readers or sensor_id in self._readers:
            self._value = self._fetch()
            self._readers.clear()
        self._readers.add(sensor_id)
        return self._value


class PSUTILBackend(Backend):
    """PSUTIL Backend class."""

    id: str = "psutil"
    name: str = "PSUTIL"
    description: str = "Obtain hardware data from psutil"

    def setup(self) -> None:
        """Configure psutil backend."""
        psutil.disk_io_counters.cache_clear()  # ty: ignore[missing-attribute]
        psutil.net_io_counters.cache_clear()  # ty: ignore[missing-attribute]
        # Lambdas look psutil up on every call, so tests can monkeypatch it.
        self._memory = _Snapshot(lambda: psutil.virtual_memory())
        self._cpu_percent = _Snapshot(lambda: psutil.cpu_percent(percpu=True))
        self._cpu_freq = _Snapshot(lambda: psutil.cpu_freq(percpu=True))
        self._disk_io = _Snapshot(
            lambda: psutil.disk_io_counters(perdisk=True, nowrap=True)
        )
        self._net_io = _Snapshot(
            lambda: psutil.net_io_counters(pernic=True, nowrap=True)
        )
        self._metadata = {"source": f"psutil {psutil.__version__}"}
        self._sensors = self._find_sensors()

    def close(self) -> None:
        """Close backend."""
        pass

    def _find_sensors(self) -> dict[str, tuple]:
        """Return list of visible devices.

        Returns
        -------
        dict[str, tuple]
            Dictionary with device ids and measurement unit.
        """
        sensors = {}

        if psutil.virtual_memory().used is not None:
            mem = psutil.virtual_memory()
            sensors["RAM_USAGE"] = (self.id, DeviceType.RAM, Unit.BYTE)
            self._metadata["total_ram_byte"] = str(mem.total)
            self._metadata["available_ram_byte"] = str(mem.available)
        else:
            log.info("RAM_USAGE not available")

        if psutil.cpu_percent(percpu=True) is not None:
            for cpu_id, _ in enumerate(psutil.cpu_percent(percpu=True)):
                sensors[f"CPU_USAGE_{cpu_id}"] = (self.id, DeviceType.CPU, Unit.PERCENT)
        else:
            log.info("CPU_USAGE not available")
        if psutil.net_io_counters(nowrap=True) is not None:
            for nid in psutil.net_if_addrs().keys():
                sensors[f"NET_WRITE_BYTES_{nid}"] = (self.id, DeviceType.NET, Unit.BYTE)
                sensors[f"NET_READ_BYTES_{nid}"] = (self.id, DeviceType.NET, Unit.BYTE)

        if psutil.disk_io_counters(nowrap=True) is not None:
            for disk in psutil.disk_io_counters(perdisk=True).keys():
                sensors[f"DISK_READ_BYTES_{disk}"] = (
                    self.id,
                    DeviceType.DISK,
                    Unit.BYTE,
                )
                sensors[f"DISK_WRITE_BYTES_{disk}"] = (
                    self.id,
                    DeviceType.DISK,
                    Unit.BYTE,
                )

        if psutil.cpu_freq(percpu=True) is not None:
            for cpu_id, _ in enumerate(psutil.cpu_freq(percpu=True)):
                sensors[f"CPU_FREQ_{cpu_id}"] = (self.id, DeviceType.CPU, Unit.HZ)
        return sensors

    def available_sensors(self) -> dict[str, tuple]:
        """Return a dictionary with all available sensors.

        Returns
        -------
        dict[str, tuple]
            Dictionary with device ids and measurement unit.
        """
        return self._sensors

    def _get_callback(self, device: str) -> Callable[[], Number]:
        """Return measuring function for each device."""
        if device == "RAM_USAGE":
            return lambda: np.uint64(self._memory.read(device).used)
        if device.startswith("CPU_USAGE_"):
            cpu = int(device.removeprefix("CPU_USAGE_"))
            return lambda: np.float32(self._cpu_percent.read(device)[cpu])
        if device.startswith("CPU_FREQ_"):
            cpu = int(device.removeprefix("CPU_FREQ_"))
            return lambda: np.float32(self._cpu_freq.read(device)[cpu].current)
        if device.startswith("DISK_READ_BYTES_"):
            disk = device.removeprefix("DISK_READ_BYTES_")
            return lambda: np.uint64(self._disk_io.read(device)[disk].read_bytes)
        if device.startswith("DISK_WRITE_BYTES_"):
            disk = device.removeprefix("DISK_WRITE_BYTES_")
            return lambda: np.uint64(self._disk_io.read(device)[disk].write_bytes)
        if device.startswith("NET_WRITE_BYTES_"):
            nic = device.removeprefix("NET_WRITE_BYTES_")
            return lambda: np.uint64(self._net_io.read(device)[nic].bytes_sent)
        if device.startswith("NET_READ_BYTES_"):
            nic = device.removeprefix("NET_READ_BYTES_")
            return lambda: np.uint64(self._net_io.read(device)[nic].bytes_recv)
        raise ValueError(f"Invalid device name: {device}")

    def get_sensors(self, device_list: set[str]) -> list[Sensor]:
        """Return desired device objects.

        Parameters
        ----------
        device_list : Set[str]
            Ids of the wanted devices.

        Returns
        -------
        list[Sensor]
            Sensor objects for the wanted devices.
        """
        devices = []
        freqs = []
        for device_name in device_list:
            if device_name == "RAM_USAGE":
                mem = psutil.virtual_memory()
                devices.append(
                    Sensor(
                        device_name,
                        DeviceType.RAM,
                        {
                            "total": str(mem.total),
                            "available": str(mem.available),
                            **self._metadata,
                        },
                        MetricMetaData(
                            Unit.BYTE,
                            Magnitude.ONE,
                            np.dtype("uint64"),
                            np.uint64(0),
                            np.uint64(np.iinfo("uint64").max),
                            np.uint64(np.iinfo("uint64").max),
                        ),
                        self._get_callback(device_name),
                    )
                )
            elif "CPU_USAGE" in device_name:
                devices.append(
                    Sensor(
                        device_name,
                        DeviceType.CPU,
                        {**self._metadata},
                        MetricMetaData(
                            Unit.PERCENT,
                            Magnitude.ONE,
                            np.dtype("float32"),
                            np.float32(0),
                            np.float32(100.0),
                            np.float32(-1),
                        ),
                        self._get_callback(device_name),
                    )
                )
            elif "BYTES" in device_name:
                devices.append(
                    Sensor(
                        device_name,
                        DeviceType.DISK if "DISK" in device_name else DeviceType.NET,
                        {**self._metadata},
                        MetricMetaData(
                            Unit.BYTE,
                            Magnitude.ONE,
                            np.dtype("uint64"),
                            np.uint64(0),
                            np.uint64(np.iinfo("uint64").max),
                            np.uint64(np.iinfo("uint64").max),
                        ),
                        self._get_callback(device_name),
                    )
                )
            elif "CPU_FREQ" in device_name:
                freqs = freqs or psutil.cpu_freq(percpu=True)
                freq = freqs[int(device_name.removeprefix("CPU_FREQ_"))]
                devices.append(
                    Sensor(
                        device_name,
                        DeviceType.CPU,
                        {**self._metadata},
                        MetricMetaData(
                            Unit.HZ,
                            Magnitude.MEGA,
                            np.dtype("float32"),
                            np.float32(freq.min),
                            np.float32(freq.max),
                            np.float32(0),
                        ),
                        self._get_callback(device_name),
                    )
                )
        return devices
