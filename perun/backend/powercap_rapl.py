"""Defines Intel RAPL related classes."""

import logging
import pprint as pp
import re
from collections.abc import Callable
from io import IOBase
from pathlib import Path

import cpuinfo
import numpy as np

from perun.backend.backend import Backend
from perun.data_model.measurement_type import Magnitude, MetricMetaData, Number, Unit
from perun.data_model.sensor import DeviceType, Sensor

log = logging.getLogger(__name__)

RAPL_PATH = "/sys/class/powercap/"

DIR_RGX = r"intel-rapl:(\d)$"
SUBDIR_RGX = r"intel-rapl:\d:\d$"


class PowercapRAPLBackend(Backend):
    """Powercap RAPL as a source of cpu and memory devices.

    Uses the powercap filesystem files to gather device information and creates metrics for each available device
    """

    id = "powercap_rapl"
    name = "Powercap RAPL"
    description = "Reads energy usage from CPUs and DRAM using Powercap RAPL"

    def setup(self) -> None:
        """Check Intel RAPL access."""
        self._files: list[IOBase] = []

        cpu_info = cpuinfo.get_cpu_info()
        self._metadata = {}
        for key, value in cpu_info.items():
            if value is not None and value != "":
                self._metadata[key] = str(value)

        self.devices: dict[str, Sensor] = {}
        log.debug(f"CPU info metadata: {pp.pformat(self._metadata)}")

        rapl_path = Path(RAPL_PATH)

        def get_callback(file: IOBase, file_path: str) -> Callable[[], Number]:
            """Create a callback function to read an energy counter from file.

            Parameters
            ----------
            file : IOBase
                Open energy counter file.
            file_path : str
                Path of the energy counter file, used in log messages.

            Returns
            -------
            Callable[[], Number]
                Function that returns the current counter value.
            """

            def func() -> Number:
                """Read the current energy counter value.

                Returns
                -------
                Number
                    Counter value, or 0 if the file could not be read.
                """
                try:
                    file.seek(0)
                    return np.uint64(file.readline().strip())
                except Exception as e:
                    log.warning(f"Error reading file: {file_path}")
                    log.exception(e)
                    return np.uint64(0)

            return func

        if not rapl_path.exists():
            raise ImportWarning("No powercap interface")

        package_devices = []
        package_files = []
        found_psys = False
        for child in rapl_path.iterdir():
            log.debug(child)
            match = re.match(DIR_RGX, child.name)
            log.debug(match)
            if match:
                energy_path = child / "energy_uj"
                log.debug(f"Path: {energy_path}")
                log.debug(f"Exists: {energy_path.exists()}")
                log.debug(f"Is file: {energy_path.is_file()}")
                # Change os.access to Path.exists() and Path.is_file(), and open with Path.open(), as it is more secure and reliable according to https://docs.python.org/3/library/os.html#os.access
                try:
                    energy_file = open(child / "energy_uj")
                except Exception as e:
                    log.debug(f"Error opening file: {child / 'energy_uj'}")
                    log.debug(e)
                    continue
                log.debug(f"Opened file: {energy_file}")

                socket = match.groups()[0]
                with open(child / "name") as file:
                    device_name = file.readline().strip()

                log.debug(device_name)

                if "dram" in device_name:
                    dev_type = DeviceType.RAM
                elif "package" in device_name:
                    dev_type = DeviceType.CPU
                # Ignoring psys interface until I get more data.
                # This paper might have no clue : https://dl.acm.org/doi/10.1145/3177754
                # elif "psys" in device_name:
                #     dev_type = DeviceType.CPU
                #     found_psys = True
                else:
                    dev_type = DeviceType.OTHER

                if dev_type != DeviceType.OTHER:
                    with open(child / "max_energy_range_uj") as file:
                        line = file.readline().strip()
                        max_energy = np.uint64(line)
                    data_type = MetricMetaData(
                        Unit.JOULE,
                        Magnitude.MICRO,
                        np.dtype("uint64"),
                        np.uint64(0),
                        max_energy,
                        max_energy,
                    )

                    log.debug(f"RAPL FILE OPENED: {energy_path}")
                    self._files.append(energy_file)
                    device = Sensor(
                        f"{dev_type.value}_{socket}_{device_name}",
                        dev_type,
                        self._metadata,
                        data_type,
                        get_callback(energy_file, str(energy_path)),
                    )

                    self.devices[device.id] = device
                    if "package" in device_name:
                        package_devices.append(device)
                        package_files.append(energy_file)

                    for grandchild in child.iterdir():
                        match = re.match(SUBDIR_RGX, grandchild.name)
                        if match:
                            with open(grandchild / "name") as file:
                                device_name = file.readline().strip()

                            if "dram" in device_name:
                                dev_type = DeviceType.RAM
                            elif "package" in device_name:
                                dev_type = DeviceType.CPU
                            # elif "psys" in device_name:
                            #     dev_type = DeviceType.CPU
                            #     found_psys = True
                            else:
                                dev_type = DeviceType.OTHER

                            if dev_type != DeviceType.OTHER:
                                with open(grandchild / "max_energy_range_uj") as file:
                                    line = file.readline().strip()
                                    max_energy = np.uint64(line)

                                data_type = MetricMetaData(
                                    Unit.JOULE,
                                    Magnitude.MICRO,
                                    np.dtype("uint64"),
                                    np.uint64(0),
                                    max_energy,
                                    max_energy,
                                )

                                grandchild_energy_path = grandchild / "energy_uj"
                                energy_file = open(grandchild_energy_path)
                                log.debug(f"RAPL FILE OPENED: {grandchild_energy_path}")
                                self._files.append(energy_file)
                                device = Sensor(
                                    f"{dev_type.value}_{socket}_{device_name}",
                                    dev_type,
                                    self._metadata,
                                    data_type,
                                    get_callback(
                                        energy_file, str(grandchild_energy_path)
                                    ),
                                )
                                log.debug(device)
                                self.devices[device.id] = device

                                if "package" in device_name:
                                    package_devices.append(device)

        if found_psys:
            for pkg, file in zip(package_devices, package_files):
                log.info(f"Closing file: {file}")
                file.close()
                del self.devices[pkg.id]

        log.debug(
            f"Powercap RAPL devices {pp.pformat([deviceId for deviceId in self.devices])}"
        )

    def close(self) -> None:
        """Backend shutdown code (does nothing for intel rapl)."""
        log.debug("Closing files")
        for file in self._files:
            log.debug(f"Closing file: {file}")
            file.close()
        return

    def available_sensors(self) -> dict[str, tuple]:
        """Return string id set of visible devices.

        Returns
        -------
        set[str]
            Set with visible device ids.
        """
        return {
            sensor_id: (self.id, sensor.type, sensor.data_type.unit)
            for sensor_id, sensor in self.devices.items()
        }

    def get_sensors(self, device_list: set[str]) -> list[Sensor]:
        """Gather device objects based on a set of device ids.

        Parameters
        ----------
        device_list : set[str]
            Set of device ids.

        Returns
        -------
        list[Sensor]
            Device objects.
        """
        return [self.devices[deviceId] for deviceId in device_list]
