"""Perun subprocess module."""

import logging
import platform
import time
from collections.abc import Callable
from configparser import ConfigParser
from multiprocessing import Queue
from multiprocessing.synchronize import Event as EventClass

import numpy as np

from perun.backend import Backend, available_backends
from perun.data_model.data import DataNode, NodeType, RawData
from perun.data_model.measurement_type import Magnitude, MetricMetaData, Number, Unit
from perun.data_model.sensor import DeviceType, Sensor
from perun.processing import (
    process_data_node,
    process_sensor_data,
)

log = logging.getLogger(__name__)


def prep_sensors(
    backends: dict[str, Backend], l_assigned_sensors: dict[str, tuple]
) -> tuple[MetricMetaData, list[Sensor]]:
    """
    Prepare sensors for monitoring.

    Parameters
    ----------
    backends : dict[str, Backend]
        A dictionary of backends.
    l_assigned_sensors : dict[str, tuple]
        A dictionary of sensor configurations.

    Returns
    -------
    tuple[list[int], MetricMetaData, list[list[Number]], list[Sensor]]
        A tuple containing the following:
        - timesteps (list[int]): A list of timesteps.
        - t_metadata (MetricMetaData): Metadata for the metrics.
        - raw_values (list[list[Number]]): A list of raw sensor values.
        - l_sensors (list[Sensor]): A list of sensors.
    """
    l_sensors: list[Sensor] = []
    for backend in backends.values():
        sensor_ids = {
            sensor_id
            for sensor_id, sensor_md in l_assigned_sensors.items()
            if sensor_md[0] == backend.id
        }
        if len(sensor_ids) > 0:
            l_sensors += backend.get_sensors(sensor_ids)

    t_metadata = MetricMetaData(
        Unit.SECOND,
        Magnitude.ONE,
        np.dtype("float64"),
        np.float64(0),
        np.finfo("float64").max,
        np.float64(-1),
    )

    return t_metadata, l_sensors


def _warn_on_slow_read(delta: float, sampling_period: float, warned: bool) -> bool:
    """Warn once if reading the sensors takes longer than the sampling period.

    A read that is slower than the configured sampling period means perun cannot
    keep up with the requested sampling rate: sampling drifts and too much data is
    being collected per step. The most common cause is having too many sensors
    enabled.

    Parameters
    ----------
    delta : float
        Time it took to read all sensors, in seconds.
    sampling_period : float
        Configured sampling period, in seconds.
    warned : bool
        Whether the warning has already been emitted for the current run.

    Returns
    -------
    bool
        Updated ``warned`` flag (``True`` once the warning has been emitted).
    """
    if not warned and delta > sampling_period:
        log.warning(
            "Reading the sensors took %.3fs, which is longer than the sampling "
            "period of %.3fs. perun cannot keep up with the requested sampling "
            "rate and is collecting more data than it can handle. This is usually "
            "caused by having too many sensors enabled. Consider filtering the "
            "sensors or backends being monitored, either through the configuration "
            "file (the 'include_sensors', 'exclude_sensors', 'include_backends' "
            "and 'exclude_backends' options in the '[monitor]' section) or the "
            "equivalent command line flags (--include-sensors, --exclude-sensors, "
            "--include-backends, --exclude-backends). Alternatively, increase the "
            "sampling period with --sampling-period.",
            delta,
            sampling_period,
        )
        return True
    return warned


def _monitoring_loop(
    l_sensors: list[Sensor],
    timesteps: list[int],
    raw_values: list[list[Number]],
    stop_condition: Callable[[float], bool],
    sampling_period: float,
    callbacks: list[Callable[[dict[str, Number]], None]] = [],
) -> None:
    timesteps.append(time.perf_counter_ns())
    values: dict[str, Number] = {}
    hostname = platform.node()
    warned = False
    for idx, device in enumerate(l_sensors):
        value = device.read()
        raw_values[idx].append(value)
        values[f"{hostname}_{device.id}"] = value

    for callback in callbacks:
        callback(values)

    delta = (time.perf_counter_ns() - timesteps[-1]) * 1e-9
    warned = _warn_on_slow_read(delta, sampling_period, warned)
    while not stop_condition(delta):
        timesteps.append(time.perf_counter_ns())
        for idx, device in enumerate(l_sensors):
            value = device.read()
            raw_values[idx].append(value)
            values[f"{hostname}_{device.id}"] = value

        for callback in callbacks:
            callback(values)
        delta = (time.perf_counter_ns() - timesteps[-1]) * 1e-9
        warned = _warn_on_slow_read(delta, sampling_period, warned)

    timesteps.append(time.perf_counter_ns())
    for idx, device in enumerate(l_sensors):
        value = device.read()
        raw_values[idx].append(value)
        values[f"{hostname}_{device.id}"] = value

    for callback in callbacks:
        callback(values)

    return


def create_node(
    timesteps: list[int],
    t_metadata: MetricMetaData,
    raw_values: list[list[Number]],
    l_sensors: list[Sensor],
    perun_config: ConfigParser,
) -> DataNode:
    """
    Create a data node from the sensor data.

    Parameters
    ----------
    timesteps : list[int]
        List of timesteps.
    t_metadata : MetricMetaData
        Metadata for the metrics.
    raw_values : list[list[Number]]
        List of raw sensor values.
    l_sensors : list[Sensor]
        A list of sensors.
    perun_config : ConfigParser
        The perun configuration.

    Returns
    -------
    DataNode
        A data node.
    """
    sensor_nodes: dict[DeviceType, list[DataNode]] = {}

    # The series is made relative to its first sample, while regions are
    # relative to the run's starttime_ns. The two time bases are expected to
    # agree: sampling starts as soon as start_event is set, so the offset
    # between them is only scheduler latency.
    # Subtract in int64 first: perf_counter_ns values do not fit a float exactly.
    t_ns = np.array(timesteps, dtype=np.int64)
    t_s = (t_ns - t_ns[0]) / 1e9

    for sensor, values in zip(l_sensors, raw_values):
        if sensor.type not in sensor_nodes:
            sensor_nodes[sensor.type] = []

        dn = DataNode(
            id=sensor.id,
            type=NodeType.SENSOR,
            metadata=sensor.metadata,
            device_type=sensor.type,
            raw_data=RawData(t_s, np.array(values), t_metadata, sensor.data_type),
        )
        # Apply processing to sensor node
        dn = process_sensor_data(dn)
        sensor_nodes[sensor.type].append(dn)

    device_group_nodes = []
    for device_type, sensors in sensor_nodes.items():
        if device_type != DeviceType.NODE:
            dn = DataNode(
                id=device_type.value,
                type=NodeType.DEVICE_GROUP,
                metadata={},
                nodes={sensor.id: sensor for sensor in sensors},
                device_type=device_type,
            )

            dn = process_data_node(dn, perun_config)
            device_group_nodes.append(dn)
        else:
            device_group_nodes.extend(sensors)

    host_node = DataNode(
        id=platform.node(),
        type=NodeType.NODE,
        metadata={},
        nodes={node.id: node for node in device_group_nodes},
    )
    return host_node


def perun_subprocess(
    queue: Queue,
    rank: int,
    l_assigned_sensors: dict[str, tuple],
    perun_config: ConfigParser,
    sp_ready_event: EventClass,
    start_event: EventClass,
    stop_event: EventClass,
    close_event: EventClass,
    sampling_period: float,
    live_callback_inits: dict[str, Callable[[], Callable[[dict[str, Number]], None]]],
) -> None:
    """Parallel function that samples energy values from hardware libraries.

    Parameters
    ----------
    queue : Queue
        Multiprocessing Queue object where the results are sent after finish.
    rank : int
        Local MPI Rank.
    l_assigned_sensors : dict[str, tuple]
        Local MPI rank sensor configuration.
    perun_config : ConfigParser
        Global perun configuration.
    sp_ready_event : EventClass
        Indicates monitoring supbrocess is ready, multiprocessing module.
    start_event : EventClass
        Indicates start of the monitored application.
    stop_event : EventClass
        Indicates the stop of a monitored application.
    close_event : EventClass
        Indicates that perun is closing, and the subprocess needs to close.
    sampling_period : float
        Sampling period in seconds.
    live_callback_inits : dict[str, Callable[[], Callable[[str, Number], None]]]
        Dictionary of live callback initializers, where the key is the name of the callback and the value is a function that returns a callable that accepts metric identifier and value.
    """
    log.debug(f"Rank {rank}: Subprocess: Entered perunSubprocess")
    backends: dict[str, Backend] = {}
    for name, backend_class in available_backends.items():
        try:
            backend_instance = backend_class()
            backends[backend_instance.id] = backend_instance
        except ImportError as ie:
            log.info(f"Missing dependencies for backend {name}")
            log.info(ie)
        except Exception as e:
            log.info(f"Unknown error loading dependecy {name}")
            log.info(e)
    log.info("Subprocess: Initialized backends.")
    (
        t_metadata,
        l_sensors,
    ) = prep_sensors(backends, l_assigned_sensors)

    # Initializing live callbacks:
    callbacks = []
    for init_func in live_callback_inits.values():
        callbacks.append(init_func())
    log.info(f"Subprocess: Initialized {len(callbacks)} live callbacks.")

    # Reset
    timesteps: list[int] = []
    raw_values: list[list[Number]] = []
    for _ in l_sensors:
        raw_values.append([])
    log.debug(f"SP: backends -- {backends}")
    log.debug(f"SP: l_sensor_config -- {l_assigned_sensors}")
    log.debug(f"Rank {rank}: perunSP lSensors: {l_sensors}")

    # Monitoring process ready
    monitoring = True
    sp_ready_event.set()

    while monitoring:
        if start_event.is_set():
            start_event.clear()
            _monitoring_loop(
                l_sensors,
                timesteps,
                raw_values,
                lambda delta: stop_event.wait(sampling_period - delta),
                sampling_period,
                callbacks,
            )
            stop_event.clear()

            log.info(f"Rank {rank}: Subprocess: Stop event received.")
            host_node = create_node(
                timesteps, t_metadata, raw_values, l_sensors, perun_config
            )
            log.info(f"Rank {rank}: Subprocess: Created data node: {host_node}")

            process_data_node(host_node, perun_config)
            log.info(f"Rank {rank}: Subprocess: Processed data node: {host_node}")
            # This should send a single processed node for the current computational node
            queue.put(host_node, block=True)
            log.info(f"Rank {rank}: Subprocess: Sent data")

            # Reset
            timesteps = []
            raw_values = []
            for _ in l_sensors:
                raw_values.append([])
        elif close_event.is_set():
            monitoring = False
        else:
            # Block on the start event instead of sleeping: the application
            # starts as soon as start_event is set, so a plain sleep here
            # would delay the first sample by up to half a sampling period
            # and drop that energy from the run.
            start_event.wait(sampling_period / 2)

    log.info("Close event recived.")

    # Close backends
    for backend in backends:
        log.debug(f"Closing backend {backend}")
        del backend

    # Close live callbacks
    for callback in live_callback_inits.values():
        log.debug(f"Closing callback {callback}")
        del callback
    return
