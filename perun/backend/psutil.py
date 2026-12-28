"""Backend based on psutil."""

import logging
from collections.abc import Callable

import numpy as np
import psutil

from perun.backend.backend import Backend
from perun.data_model.measurement_type import Magnitude, MetricMetaData, Number, Unit
from perun.data_model.sensor import DeviceType, Sensor

log = logging.getLogger(__name__)


class PSUTILBackend(Backend):
    """PSUTIL Backend class."""

    id: str = "psutil"
    name: str = "PSUTIL"
    description: str = "Obtain hardware data from psutil"

    def setup(self) -> None:
        """Configure psutil backend."""
        psutil.disk_io_counters.cache_clear()  # ty: ignore[missing-attribute]
        psutil.net_io_counters.cache_clear()  # ty: ignore[missing-attribute]
        self._metadata = {"source": f"psutil {psutil.__version__}"}
        self._cpu_usage: dict[int, float] = {}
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

    def _read_cpu_usage(self, cpu_id: int) -> float:
        """Return the usage of a single CPU since its last reading.

        ``psutil.cpu_percent`` measures the usage of all CPUs since its last call, so it must only be called
        once per sample. The values are kept until each CPU has been read, and a new measurement is taken when
        the value of a CPU was already used.

        Parameters
        ----------
        cpu_id : int
            Index of the CPU.

        Returns
        -------
        float
            CPU usage in percent.
        """
        if cpu_id not in self._cpu_usage:
            self._cpu_usage = dict(enumerate(psutil.cpu_percent(percpu=True)))
        return self._cpu_usage.pop(cpu_id)

    def _get_callback(self, device: str) -> Callable[[], Number]:
        """Return measuring function for each device."""
        if device == "RAM_USAGE":

            def func() -> Number:
                return np.uint64(psutil.virtual_memory().used)

        elif device.startswith("CPU_USAGE_"):
            cpu_id = int(device.split("_")[-1])

            def func() -> Number:
                return np.float32(self._read_cpu_usage(cpu_id))

        elif device.startswith("DISK_READ_BYTES_"):
            disk_id = device.split("_")[-1]

            def func() -> Number:
                return np.uint64(
                    psutil.disk_io_counters(perdisk=True, nowrap=True)[
                        disk_id
                    ].read_bytes
                )  # type: ignore[union-attr]

        elif device.startswith("DISK_WRITE_BYTES_"):
            disk_id = device.split("_")[-1]

            def func() -> Number:
                return np.uint64(
                    psutil.disk_io_counters(perdisk=True, nowrap=True)[
                        disk_id
                    ].write_bytes
                )  # type: ignore[union-attr]

        elif device.startswith("NET_WRITE_BYTES_"):
            nid = device.split("_")[-1]

            def func() -> Number:
                return np.uint64(
                    psutil.net_io_counters(pernic=True, nowrap=True)[nid].bytes_sent
                )

        elif device.startswith("NET_READ_BYTES_"):
            nid = device.split("_")[-1]

            def func() -> Number:
                return np.uint64(
                    psutil.net_io_counters(pernic=True, nowrap=True)[nid].bytes_recv
                )

        elif device.startswith("CPU_FREQ_"):
            cpu_id = int(device.split("_")[-1])

            def func() -> Number:
                return np.float32(psutil.cpu_freq(percpu=True)[cpu_id].current)

        else:
            raise ValueError("Invalid device name")

        return func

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
                id = int(device_name.split("_")[-1])
                devices.append(
                    Sensor(
                        device_name,
                        DeviceType.CPU,
                        {**self._metadata},
                        MetricMetaData(
                            Unit.HZ,
                            Magnitude.MEGA,
                            np.dtype("float32"),
                            np.float32(psutil.cpu_freq(percpu=True)[id].min),
                            np.float32(psutil.cpu_freq(percpu=True)[id].max),
                            np.float32(0),
                        ),
                        self._get_callback(device_name),
                    )
                )
        return devices
