"""Nvidia Mangement Library Source definition."""

import logging
from collections.abc import Callable
from typing import Any

import numpy as np

from perun.backend.backend import Backend
from perun.data_model.measurement_type import Magnitude, MetricMetaData, Number, Unit
from perun.data_model.sensor import DeviceType, Sensor
from perun.util import optional_import

log = logging.getLogger(__name__)


class NVMLBackend(Backend):
    """NVMLSource class.

    Setups connection to NVML and creates relevant devices
    """

    id = "nvml"
    name = "NVIDIA ML"
    description: str = "Access GPU information from NVML python bindings"

    def setup(self) -> None:
        """Init pynvml and gather number of devices."""
        self.pynvml = optional_import(
            "pynvml", extra="nvidia", feature="NVIDIA GPU monitoring"
        )
        self.pynvml.nvmlInit()
        device_count = self.pynvml.nvmlDeviceGetCount()
        self._metadata = {
            "cuda_version": str(self.pynvml.nvmlSystemGetCudaDriverVersion()),
            "driver_version": str(self.pynvml.nvmlSystemGetDriverVersion()),
            "source": "Nvidia Managment Library",
        }

        self.clock_types = {
            "CLOCK_SM": self.pynvml.NVML_CLOCK_SM,
            "CLOCK_MEM": self.pynvml.NVML_CLOCK_MEM,
            "CLOCK_GRAPHICS": self.pynvml.NVML_CLOCK_GRAPHICS,
        }

        log.info(f"NVML Device count: {device_count}")
        self.devices = self._find_sensors()

    def close(self) -> None:
        """Backend shutdown code."""
        if hasattr(self, "pynvml") and self.pynvml:
            try:
                self.pynvml.nvmlShutdown()
            except self.pynvml.NVMLError_Uninitialized as e:
                log.info(e)
            except Exception as e:
                log.warning(e)

    def _find_sensors(self) -> dict[str, tuple]:
        """Return string ids of visible devices.

        Returns
        -------
        set[str]
            Set with sensor ids.
        """
        devices = {}
        for i in range(self.pynvml.nvmlDeviceGetCount()):
            handle = self.pynvml.nvmlDeviceGetHandleByIndex(i)
            try:
                if np.uint32(self.pynvml.nvmlDeviceGetPowerUsage(handle)) > 0:
                    devices[f"CUDA:{i}_POWER"] = (self.id, DeviceType.GPU, Unit.WATT)
            except self.pynvml.NVMLError as e:
                log.info(e)
                log.info(f"Could not get power usage for device {handle}")

            try:
                if np.uint64(self.pynvml.nvmlDeviceGetMemoryInfo(handle).used) > 0:
                    devices[f"CUDA:{i}_MEM"] = (self.id, DeviceType.GPU, Unit.BYTE)
            except self.pynvml.NVMLError as e:
                log.info(e)
                log.info(f"Could not get memory usage for device {handle}")

            for clock_name, clock_id in self.clock_types.items():
                try:
                    if (
                        np.uint32(self.pynvml.nvmlDeviceGetClockInfo(handle, clock_id))
                        > 0
                    ):
                        devices[f"CUDA:{i}_{clock_name}"] = (
                            self.id,
                            DeviceType.GPU,
                            Unit.HZ,
                        )
                except self.pynvml.NVMLError as e:
                    log.info(e)
                    log.info(f"Could not get {clock_name} usage for device {handle}")

        return devices

    def available_sensors(self) -> dict[str, tuple]:
        """Return a dictionary with all available sensors.

        Each entry contains the backend id and type of sensor.

        Returns
        -------
        dict[str, tuple]
            Dictionary with device ids and measurement unit.
        """
        return self.devices

    def get_sensors(self, device_list: set[str]) -> list[Sensor]:
        """Gather sensor object based on a set of device ids.

        Parameters
        ----------
        device_list : set[str]
            Set containing divice ids.

        Returns
        -------
        list[Sensor]
            List with Sensor objects.
        """
        self.pynvml.nvmlInit()

        devices = []

        for device_id in device_list:
            # device_id has the form "CUDA:<idx>_<measurement>", e.g. "CUDA:10_POWER".
            # Split on ":" to drop the prefix, then on the first "_" to separate the
            # device index from the measurement. Using [0] here would truncate indices
            # with more than one digit (e.g. GPU 10 -> 1).
            index_and_unit = device_id.split(":", 1)[1]
            device_idx = int(index_and_unit.split("_", 1)[0])
            measurement_unit = device_id.split("_", 1)[1]

            if measurement_unit == "POWER":
                devices.append(self._get_power_sensor(device_idx))
            elif measurement_unit == "MEM":
                devices.append(self._get_memory_sensor(device_idx))
            elif measurement_unit.startswith("CLOCK"):
                devices.append(self._get_clock_sensor(device_idx, measurement_unit))

        return devices

    def _get_power_sensor(self, device_idx: int) -> Sensor:
        handle = self.pynvml.nvmlDeviceGetHandleByIndex(device_idx)
        uuid = self.pynvml.nvmlDeviceGetUUID(handle)
        log.debug(f"Index: {device_idx} - UUID : {uuid}")

        name = f"CUDA:{device_idx}"
        device_type = DeviceType.GPU
        device_metadata = {
            "uuid": uuid,
            "name": str(self.pynvml.nvmlDeviceGetName(handle)),
            **self._metadata,
        }
        try:
            max_power: Number = np.uint32(
                self.pynvml.nvmlDeviceGetPowerManagementDefaultLimit(handle)
            )
            log.debug(f"Device {uuid} Max Power : {max_power}")
        except self.pynvml.NVMLError as e:
            log.info(f"Could not get max power for device {uuid}")
            log.info(e)
            max_power = np.uint32(np.iinfo("uint32").max)

        data_type = MetricMetaData(
            Unit.WATT,
            Magnitude.MILLI,
            np.dtype("uint32"),
            np.uint32(0),
            max_power,
            np.uint32(0),
        )
        return Sensor(
            name + "_POWER",
            device_type,
            device_metadata,
            data_type,
            self._get_power_callback(handle),
        )

    def _get_power_callback(self, handle: Any) -> Callable[[], Number]:
        def func() -> Number:
            try:
                return np.uint32(self.pynvml.nvmlDeviceGetPowerUsage(handle))
            except self.pynvml.NVMLError as e:
                log.warning(
                    f"Could not get power usage for device {self.pynvml.nvmlDeviceGetUUID(handle)}"
                )
                log.exception(e)
                return np.uint32(0)

        return func

    def _get_memory_sensor(self, device_idx: int) -> Sensor:
        handle = self.pynvml.nvmlDeviceGetHandleByIndex(device_idx)
        uuid = self.pynvml.nvmlDeviceGetUUID(handle)
        log.debug(f"Index: {device_idx} - UUID : {uuid}")

        name = f"CUDA:{device_idx}"
        device_type = DeviceType.GPU
        device_metadata = {
            "uuid": uuid,
            "name": str(self.pynvml.nvmlDeviceGetName(handle)),
            **self._metadata,
        }

        try:
            max_memory: Number = np.uint64(
                self.pynvml.nvmlDeviceGetMemoryInfo(handle).total
            )
            log.debug(f"Device {device_idx} Max Memory : {max_memory}")
        except self.pynvml.NVMLError as e:
            log.info(f"Could not get max memory for device {device_idx}")
            log.info(e)
            max_memory = np.uint64(np.iinfo("uint64").max)

        data_type = MetricMetaData(
            Unit.BYTE,
            Magnitude.ONE,
            np.dtype("uint64"),
            np.uint64(0),
            max_memory,
            np.uint64(0),
        )
        return Sensor(
            name + "_MEM",
            device_type,
            device_metadata,
            data_type,
            self._get_used_mem_callback(handle),
        )

    def _get_used_mem_callback(self, handle: Any) -> Callable[[], Number]:
        def func() -> Number:
            try:
                return np.uint64(self.pynvml.nvmlDeviceGetMemoryInfo(handle).used)
            except self.pynvml.NVMLError as e:
                log.warning(
                    f"Could not get memory usage for device {self.pynvml.nvmlDeviceGetUUID(handle)}"
                )
                log.exception(e)
                return np.uint64(0)

        return func

    def _get_clock_sensor(self, device_idx: int, clock_type: str) -> Sensor:
        handle = self.pynvml.nvmlDeviceGetHandleByIndex(device_idx)
        uuid = self.pynvml.nvmlDeviceGetUUID(handle)
        log.debug(f"Index: {device_idx} - UUID : {uuid}")

        name = f"CUDA:{device_idx}"
        device_type = DeviceType.GPU
        device_metadata = {
            "uuid": uuid,
            "name": str(self.pynvml.nvmlDeviceGetName(handle)),
            **self._metadata,
        }

        try:
            max_clock = np.uint32(
                self.pynvml.nvmlDeviceGetMaxClockInfo(
                    handle, self.clock_types[clock_type]
                )
            )
            log.debug(f"Device {device_idx} Max Clock {clock_type} : {max_clock}")
        except self.pynvml.NVMLError as e:
            log.info(f"Could not get max clock {clock_type} for device {device_idx}")
            log.info(e)
            max_clock = np.uint32(np.iinfo("uint32").max)

        try:
            current_clock = np.uint32(
                self.pynvml.nvmlDeviceGetClockInfo(handle, self.clock_types[clock_type])
            )
            log.debug(
                f"Device {device_idx} Current Clock {clock_type} : {current_clock}"
            )
        except self.pynvml.NVMLError as e:
            log.info(
                f"Could not get current clock {clock_type} for device {device_idx}"
            )
            log.info(e)
            current_clock = np.uint32(0)

        data_type = MetricMetaData(
            Unit.HZ,
            Magnitude.MEGA,
            np.dtype("uint32"),
            np.uint32(0),
            max_clock,
            np.uint32(0),
        )
        return Sensor(
            name + f"_{clock_type}",
            device_type,
            device_metadata,
            data_type,
            self._get_clock_callback(handle, self.clock_types[clock_type]),
        )

    def _get_clock_callback(self, handle: Any, clock_type: Any) -> Callable[[], Number]:
        def func() -> Number:
            try:
                return np.uint32(self.pynvml.nvmlDeviceGetClockInfo(handle, clock_type))
            except self.pynvml.NVMLError as e:
                log.warning(
                    f"Could not get clock for device {self.pynvml.nvmlDeviceGetUUID(handle)}"
                )
                log.exception(e)
                return np.uint32(0)

        return func
