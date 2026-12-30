"""Processing Module."""

import copy
import logging
from configparser import ConfigParser
from datetime import datetime
from itertools import chain
from typing import Any

import numpy as np
import numpy.typing as npt

from perun.data_model.data import (
    AggregateType,
    DataNode,
    Metric,
    MetricType,
    NodeType,
    RawData,
    Region,
    Stats,
)
from perun.data_model.measurement_type import Magnitude, MetricMetaData, Number, Unit
from perun.data_model.sensor import DeviceType

log = logging.getLogger(__name__)


def _counter_energy_deltas(values: npt.NDArray, v_md: MetricMetaData) -> npt.NDArray:
    """Return the energy consumed between consecutive samples of an energy counter.

    Counter overflows are corrected using the maximum value of the counter.

    Parameters
    ----------
    values : npt.NDArray
        Raw energy counter readings.
    v_md : MetricMetaData
        Metadata of the counter readings.

    Returns
    -------
    npt.NDArray
        Energy deltas between samples, in the counter's own unit and magnitude.
    """
    max_value = v_md.max
    dtype = v_md.dtype.name  # type: ignore

    d_energy = np.diff(values)

    if "uint" in dtype:
        idx = d_energy >= max_value
        max_dtype = np.iinfo(dtype).max
        d_energy[idx] = max_value + d_energy[idx] - max_dtype
    else:
        idx = d_energy <= 0
        d_energy[idx] = d_energy[idx] + max_value
    return d_energy


def _counter_total_and_rate(
    deltas: npt.NDArray, t_s: npt.NDArray, fallback_series: npt.NDArray
) -> tuple[np.float32, np.float32]:
    """Return the total and the average rate of a cumulative counter.

    The counter already holds the exact total. Re-integrating the series derived
    from it would mis-weight the first and last intervals.

    Parameters
    ----------
    deltas : npt.NDArray
        Counter differences between consecutive samples, in the base unit.
    t_s : npt.NDArray
        Sample times in seconds.
    fallback_series : npt.NDArray
        Rate series derived from the counter. Its mean is the average rate if no
        time passed between the first and last sample.

    Returns
    -------
    tuple[np.float32, np.float32]
        Sum of the deltas and that sum divided by the elapsed time.
    """
    total = deltas.sum(dtype="float64")
    duration_s = float(t_s[-1] - t_s[0])
    rate = total / duration_s if duration_s > 0 else np.mean(fallback_series)
    return np.float32(total), np.float32(rate)


def process_energy_data(
    raw_data: RawData,
    start: Number | None = None,
    end: Number | None = None,
) -> tuple[Any, Any]:
    """Calculate total energy and average power from an energy or power time series.

    Using the start and end parameters the results can be limited to certain areas of the application run.

    For cumulative energy counters (unit JOULE, e.g. RAPL), the total energy over the whole series is the
    counter difference between the first and last sample, and the average power is that energy divided by the
    elapsed time. The counter is also turned into a power series, which replaces ``raw_data.values``.

    Parameters
    ----------
    raw_data : RawData
        Raw Data from sensor.
    start : Number | None, optional
        Start time of region, by default None.
    end : Number | None, optional
        End time of region, by default None.

    Returns
    -------
    _type_
       Tuple with total energy in joules and avg power in watts.
    """
    t_s = raw_data.timesteps.astype("float64")
    t_s *= raw_data.t_md.mag.value / Magnitude.ONE.value
    mag_factor = raw_data.v_md.mag.value / Magnitude.ONE.value

    # Energy (J) consumed between consecutive samples, if the sensor is an energy counter.
    counter_d_energy_j: npt.NDArray | None = None

    if raw_data.v_md.unit == Unit.JOULE:
        # If getting energy, transform to power
        e_j = raw_data.values
        d_counter = _counter_energy_deltas(e_j, raw_data.v_md)
        counter_d_energy_j = d_counter.astype("float64") * mag_factor
        d_energy = d_counter.astype("float32")

        dt = np.diff(t_s)
        # Guard against division by zero for samples taken at the same instant.
        dt[dt == 0] = np.finfo("float64").eps

        # Transform the energy series to a power series
        power_w = (d_energy / dt).astype("float32")
        power_w = np.insert(power_w, 0, power_w[0])
        power_w *= mag_factor

        raw_data.alt_values = e_j
        raw_data.alt_v_md = raw_data.v_md

        raw_data.values = power_w
        raw_data.v_md = MetricMetaData(
            Unit.WATT,
            Magnitude.ONE,
            np.dtype("float32"),
            np.float32(0),
            np.finfo("float32").max,
            np.float32(-1),
        )

    elif raw_data.v_md.unit == Unit.WATT:
        power_w = raw_data.values.astype("float32") * mag_factor
    else:
        raise ValueError(
            "processEnergyData expects a sensor with unit JOULE or WATT, "
            f"got {raw_data.v_md.unit}."
        )

    if start and end:
        t_s, power_w = get_interpolated_values(t_s, power_w, start, end)
    elif counter_d_energy_j is not None and len(t_s) > 1:
        return _counter_total_and_rate(counter_d_energy_j, t_s, power_w)

    avg_power_w = np.mean(power_w)
    if np.__version__[0] == "1":
        energy_j = np.trapz(power_w, x=t_s)  # ty: ignore[missing-attribute]
    else:
        energy_j = np.trapezoid(power_w, x=t_s)

    return energy_j, avg_power_w


def process_io_data(
    raw_data: RawData,
    start: Number | None = None,
    end: Number | None = None,
) -> tuple[Any, Any]:
    """Calculate total bytes and average bandwidth from a byte counter series.

    Network and disk IO sensors report a cumulative byte counter. The raw
    counter values on their own are not very useful, so this function converts
    them into an IO bandwidth (bytes per second) series, in the same spirit as
    :func:`process_energy_data`, which turns an energy counter into a power
    series.

    Just like :func:`process_energy_data`, when the input is a cumulative byte
    counter (unit ``BYTE``) this function **mutates** ``raw_data`` in place: the
    original cumulative counter is stored in ``raw_data.alt_values`` /
    ``raw_data.alt_v_md`` and ``raw_data.values`` / ``raw_data.v_md`` are
    replaced with the bandwidth series (unit ``BYTES_PER_SECOND``).

    For byte counters, the total over the whole series is the counter difference
    between the first and last sample, and the average bandwidth is that total
    divided by the elapsed time.

    Using the start and end parameters the results can be limited to certain
    areas of the application run.

    Parameters
    ----------
    raw_data : RawData
        Raw data from a cumulative byte counter sensor.
    start : Number | None, optional
        Start time of region, by default None.
    end : Number | None, optional
        End time of region, by default None.

    Returns
    -------
    tuple[Any, Any]
        Tuple with the total number of bytes transferred and the average
        bandwidth in bytes per second.
    """
    t_s = raw_data.timesteps.astype("float64")
    t_s *= raw_data.t_md.mag.value / Magnitude.ONE.value
    mag_factor = raw_data.v_md.mag.value / Magnitude.ONE.value

    # Bytes transferred between consecutive samples, if the sensor is a byte counter.
    counter_d_bytes: npt.NDArray | None = None

    if raw_data.v_md.unit == Unit.BYTE:
        # Cumulative byte counter -> bytes transferred between samples.
        bytes_v = raw_data.values
        d_counter = np.diff(bytes_v)
        counter_d_bytes = d_counter.astype("float64") * mag_factor
        d_bytes = d_counter.astype("float32")

        dt = np.diff(t_s)
        # Guard against division by zero for samples taken at the (nearly) same
        # instant.
        dt[dt == 0] = np.finfo("float64").eps

        # Transform the cumulative byte series into a bandwidth series. The
        # magnitude factor is applied to the resulting rate, exactly like the
        # energy -> power transformation.
        bandwidth_bps = (d_bytes / dt).astype("float32")
        bandwidth_bps = np.insert(bandwidth_bps, 0, bandwidth_bps[0])
        bandwidth_bps *= mag_factor

        # Keep the original cumulative counter around, and expose the bandwidth
        # series as the sensor's main values, mirroring process_energy_data.
        raw_data.alt_values = bytes_v
        raw_data.alt_v_md = raw_data.v_md

        raw_data.values = bandwidth_bps
        raw_data.v_md = MetricMetaData(
            Unit.BYTES_PER_SECOND,
            Magnitude.ONE,
            np.dtype("float32"),
            np.float32(0),
            np.finfo("float32").max,
            np.float32(-1),
        )

    elif raw_data.v_md.unit == Unit.BYTES_PER_SECOND:
        bandwidth_bps = raw_data.values.astype("float32") * mag_factor
    else:
        raise ValueError(
            "processIOData expects a sensor with unit BYTE or BYTES_PER_SECOND, "
            f"got {raw_data.v_md.unit}."
        )
    if start and end:
        t_s, bandwidth_bps = get_interpolated_values(t_s, bandwidth_bps, start, end)
    elif counter_d_bytes is not None and len(t_s) > 1:
        return _counter_total_and_rate(counter_d_bytes, t_s, bandwidth_bps)

    avg_bandwidth_bps = np.mean(bandwidth_bps)
    if np.__version__[0] == "1":
        total_bytes = np.trapz(bandwidth_bps, x=t_s)  # ty: ignore[missing-attribute]
    else:
        total_bytes = np.trapezoid(bandwidth_bps, x=t_s)

    return total_bytes, avg_bandwidth_bps


def process_sensor_data(sensor_data: DataNode) -> DataNode:
    """Calculate metrics based on raw values.

    Parameters
    ----------
    sensor_data : DataNode
        DataNode with raw sensor data.

    Returns
    -------
    DataNode
        DataNode with computed metrics.
    """
    if sensor_data.type == NodeType.SENSOR and sensor_data.raw_data:
        raw_data = sensor_data.raw_data

        runtime: float = raw_data.timesteps[-1].item()
        sensor_data.metrics[MetricType.RUNTIME] = Metric(
            MetricType.RUNTIME, runtime, raw_data.t_md, AggregateType.MAX
        )

        if raw_data.v_md.unit == Unit.JOULE or raw_data.v_md.unit == Unit.WATT:
            energy_j, power_w = process_energy_data(raw_data)

            energy_metric = Metric(
                MetricType.ENERGY,
                energy_j,
                MetricMetaData(
                    Unit.JOULE,
                    Magnitude.ONE,
                    np.dtype("float32"),
                    np.float32(0),
                    np.finfo("float32").max,
                    np.float32(-1),
                ),
                AggregateType.SUM,
            )
            power_metric = Metric(
                MetricType.POWER,
                power_w,
                MetricMetaData(
                    Unit.WATT,
                    Magnitude.ONE,
                    np.dtype("float32"),
                    np.float32(0),
                    np.finfo("float32").max,
                    np.float32(-1),
                ),
                AggregateType.SUM,
            )

            sensor_data.metrics[MetricType.ENERGY] = energy_metric
            sensor_data.metrics[MetricType.POWER] = power_metric

            if sensor_data.device_type == DeviceType.CPU:
                sensor_data.metrics[MetricType.CPU_ENERGY] = energy_metric.copy()
                sensor_data.metrics[MetricType.CPU_ENERGY].type = MetricType.CPU_ENERGY
                sensor_data.metrics[MetricType.CPU_POWER] = power_metric.copy()
                sensor_data.metrics[MetricType.CPU_POWER].type = MetricType.CPU_POWER

            elif sensor_data.device_type == DeviceType.GPU:
                sensor_data.metrics[MetricType.GPU_ENERGY] = energy_metric.copy()
                sensor_data.metrics[MetricType.GPU_ENERGY].type = MetricType.GPU_ENERGY
                sensor_data.metrics[MetricType.GPU_POWER] = power_metric.copy()
                sensor_data.metrics[MetricType.GPU_POWER].type = MetricType.GPU_POWER

            elif sensor_data.device_type == DeviceType.RAM:
                sensor_data.metrics[MetricType.DRAM_ENERGY] = energy_metric.copy()
                sensor_data.metrics[
                    MetricType.DRAM_ENERGY
                ].type = MetricType.DRAM_ENERGY
                sensor_data.metrics[MetricType.DRAM_POWER] = power_metric.copy()
                sensor_data.metrics[MetricType.DRAM_POWER].type = MetricType.DRAM_POWER

            elif sensor_data.device_type == DeviceType.OTHER:
                sensor_data.metrics[MetricType.OTHER_ENERGY] = energy_metric.copy()
                sensor_data.metrics[
                    MetricType.OTHER_ENERGY
                ].type = MetricType.OTHER_ENERGY
                sensor_data.metrics[MetricType.OTHER_POWER] = power_metric.copy()
                sensor_data.metrics[
                    MetricType.OTHER_POWER
                ].type = MetricType.OTHER_POWER

        elif raw_data.v_md.unit == Unit.PERCENT:
            if sensor_data.device_type == DeviceType.CPU:
                metric_type = MetricType.CPU_UTIL
            elif sensor_data.device_type == DeviceType.GPU:
                metric_type = MetricType.GPU_UTIL
            else:
                metric_type = MetricType.OTHER_UTIL

            sensor_data.metrics[metric_type] = Metric(
                metric_type,
                np.mean(raw_data.values),  # type: ignore[arg-type]
                raw_data.v_md,
                AggregateType.MEAN,
            )
        elif raw_data.v_md.unit == Unit.BYTE:
            bytes_v = raw_data.values

            if sensor_data.device_type in {DeviceType.NET, DeviceType.DISK}:
                # Network and disk sensors expose a cumulative byte counter.
                # The raw counter is not very useful on its own, so we report
                # the IO bandwidth (bytes per second) instead, similar to how
                # the energy counter is turned into power.
                if sensor_data.device_type == DeviceType.NET:
                    metric_type = (
                        MetricType.NET_READ
                        if "READ" in sensor_data.id
                        else MetricType.NET_WRITE
                    )
                else:
                    metric_type = (
                        MetricType.DISK_READ
                        if "READ" in sensor_data.id
                        else MetricType.DISK_WRITE
                    )

                _, avg_bandwidth = process_io_data(raw_data)
                result = avg_bandwidth
                agg_type = AggregateType.SUM
                bandwidth_md = MetricMetaData(
                    Unit.BYTES_PER_SECOND,
                    Magnitude.ONE,
                    np.dtype("float32"),
                    np.float32(0),
                    np.finfo("float32").max,
                    np.float32(-1),
                )
                sensor_data.metrics[metric_type] = Metric(
                    metric_type,
                    np.float32(result),
                    bandwidth_md,
                    agg_type,
                )
            else:
                if sensor_data.device_type == DeviceType.GPU:
                    metric_type = MetricType.GPU_MEM
                elif sensor_data.device_type == DeviceType.RAM:
                    metric_type = MetricType.DRAM_MEM
                else:
                    metric_type = MetricType.OTHER_MEM

                result = bytes_v.mean()
                agg_type = AggregateType.SUM
                sensor_data.metrics[metric_type] = Metric(
                    metric_type,
                    result.astype(raw_data.v_md.dtype),
                    raw_data.v_md,
                    agg_type,
                )

        sensor_data.processed = True
    return sensor_data


def process_data_node(
    data_node: DataNode, perun_config: ConfigParser, force_process: bool = False
) -> DataNode:
    """Recursively calculate metrics on the data_node tree.

    Parameters
    ----------
    data_node : DataNode
        Root data node tree.
    perun_config : ConfigParser
        Perun configuration.
    force_process : bool, optional
        Force recomputation of child node metrics, by default False.

    Returns
    -------
    DataNode
        Data node with computed metrics.
    """
    # Regions
    if data_node.regions:
        start = datetime.now()
        unprocessed_regions = []
        for region in data_node.regions.values():
            if not region.processed:
                add_run_and_runtime_info_to_region(region)
                region.processed = True
                unprocessed_regions.append(region)

        process_regions_with_sensor_data(unprocessed_regions, data_node)
        duration = datetime.now() - start
        log.info(f"Region processing duration: {duration}")

    aggregated_metrics: dict[MetricType, list[Metric]] = {}
    for _, sub_node in data_node.nodes.items():
        # Make sure sub nodes have their metrics ready
        if not sub_node.processed or force_process:
            if sub_node.type == NodeType.SENSOR:
                sub_node = process_sensor_data(sub_node)
            else:
                sub_node = process_data_node(
                    sub_node, perun_config=perun_config, force_process=force_process
                )

        if data_node.device_type in {
            DeviceType.SYSIO,
            DeviceType.SOCKET,
            DeviceType.OTHER,
        }:
            continue

        if data_node.type == NodeType.APP:
            for sub_sub_node in sub_node.nodes.values():
                for metric_type, metric in sub_sub_node.metrics.items():
                    if isinstance(metric, Metric):
                        if metric_type in aggregated_metrics:
                            aggregated_metrics[metric_type].append(metric)
                        else:
                            aggregated_metrics[metric_type] = [metric]

        else:
            for metric_type, metric in sub_node.metrics.items():
                if isinstance(metric, Metric):
                    if metric_type in aggregated_metrics:
                        aggregated_metrics[metric_type].append(metric)
                    else:
                        aggregated_metrics[metric_type] = [metric]

    for metric_type, metrics in aggregated_metrics.items():
        agg_type = metrics[0].agg
        metric_md = metrics[0].metric_md
        if data_node.type == NodeType.MULTI_RUN or data_node.type == NodeType.APP:
            data_node.metrics[metric_type] = Stats.from_metrics(metrics)
        else:
            if agg_type == AggregateType.MEAN:
                aggregated_value = np.array([metric.value for metric in metrics]).mean()
            elif agg_type == AggregateType.MAX:
                aggregated_value = np.array([metric.value for metric in metrics]).max()
            elif agg_type == AggregateType.MIN:
                aggregated_value = np.array([metric.value for metric in metrics]).min()
            else:
                aggregated_value = np.array([metric.value for metric in metrics]).sum()

            data_node.metrics[metric_type] = Metric(
                metric_type, aggregated_value, metric_md, agg_type
            )

    # Apply power overhead to each computational node if there is power data available.
    if data_node.type == NodeType.NODE and MetricType.POWER in data_node.metrics:
        power_overhead = perun_config.getfloat("post-processing", "power_overhead")
        data_node.metrics[MetricType.POWER].value += power_overhead
        runtime = data_node.metrics[MetricType.RUNTIME].value
        data_node.metrics[MetricType.ENERGY].value += runtime * power_overhead

    # If there is energy data, apply PUE, and convert to currency and CO2 emmisions.
    if data_node.type == NodeType.RUN and MetricType.ENERGY in data_node.metrics:
        pue = perun_config.getfloat("post-processing", "pue")
        emissions_factor = perun_config.getfloat("post-processing", "emissions_factor")
        price_factor = perun_config.getfloat("post-processing", "price_factor")
        total_energy = data_node.metrics[MetricType.ENERGY].value * pue
        data_node.metrics[MetricType.ENERGY].value = total_energy
        e_k_wh = total_energy / (3600 * 1e3)

        cost_metric = Metric(
            MetricType.MONEY,
            e_k_wh * price_factor,
            MetricMetaData(
                Unit.SCALAR,
                Magnitude.ONE,
                np.dtype("float32"),
                np.float32(0),
                np.finfo("float32").max,
                np.float32(0),
            ),
            AggregateType.SUM,
        )

        co2_emissions = Metric(
            MetricType.CO2,
            e_k_wh * emissions_factor,
            MetricMetaData(
                Unit.GRAM,
                Magnitude.ONE,
                np.dtype("float32"),
                np.float32(0),
                np.finfo("float32").max,
                np.float32(0),
            ),
            AggregateType.SUM,
        )
        data_node.metrics[MetricType.MONEY] = cost_metric
        data_node.metrics[MetricType.CO2] = co2_emissions

    data_node.processed = True
    return data_node


def process_regions_with_sensor_data(
    regions: list[Region], data_node: DataNode
) -> None:
    """Complete region information using sensor data found on the data node (in place op).

    Parameters
    ----------
    regions : list[Region]
        List of regions that use the same data node.
    data_node : DataNode
        Data node with sensor data.
    """
    log.debug(f"Processing regions with sensor data: {len(regions)}")
    base_array = [
        {
            rank: [0.0 for _ in range(region.raw_data[rank].shape[0] // 2)]
            for rank in region.raw_data.keys()
        }
        for region in regions
    ]

    region_array_dict: dict[MetricType, list[list[dict[int, list[float]]] | bool]] = {
        MetricType.POWER: [copy.deepcopy(base_array), False],
        MetricType.CPU_UTIL: [copy.deepcopy(base_array), False],
        MetricType.DRAM_MEM: [copy.deepcopy(base_array), False],
        MetricType.GPU_MEM: [copy.deepcopy(base_array), False],
        MetricType.NET_READ: [copy.deepcopy(base_array), False],
        MetricType.NET_WRITE: [copy.deepcopy(base_array), False],
        MetricType.DISK_READ: [copy.deepcopy(base_array), False],
        MetricType.DISK_WRITE: [copy.deepcopy(base_array), False],
    }

    for host_node in data_node.nodes.values():
        # Get relevant ranks
        ranks = host_node.metadata["mpi_ranks"]
        for device_node in host_node.nodes.values():
            if (
                device_node.device_type == DeviceType.CPU
                or device_node.device_type == DeviceType.GPU
                or device_node.device_type == DeviceType.RAM
                or device_node.device_type == DeviceType.NET
                or device_node.device_type == DeviceType.DISK
            ):
                for sensor_node in device_node.nodes.values():
                    if sensor_node.raw_data:
                        raw_data = sensor_node.raw_data
                        measuring_unit = raw_data.v_md.unit
                        for region_idx, region in enumerate(regions):
                            for rank in ranks:
                                if rank in region.raw_data:
                                    events = region.raw_data[rank]
                                    for i in range(events.shape[0] // 2):
                                        if (
                                            measuring_unit == Unit.JOULE
                                            or measuring_unit == Unit.WATT
                                        ):
                                            _, power_w = process_energy_data(
                                                raw_data,
                                                events[i * 2].item(),
                                                events[i * 2 + 1].item(),
                                            )
                                            region_array_dict[MetricType.POWER][0][  # type: ignore
                                                region_idx
                                            ][rank][i] += power_w
                                            region_array_dict[MetricType.POWER][1] = (
                                                True
                                            )
                                        elif (
                                            measuring_unit == Unit.PERCENT
                                            and device_node.device_type
                                            == DeviceType.CPU
                                        ):
                                            _, values = get_interpolated_values(
                                                raw_data.timesteps.astype("float64"),
                                                raw_data.values,
                                                events[i * 2].item(),
                                                events[i * 2 + 1].item(),
                                            )
                                            region_array_dict[MetricType.CPU_UTIL][0][  # type: ignore
                                                region_idx
                                            ][rank][i] += np.mean(
                                                values, dtype="float32"
                                            )
                                            region_array_dict[MetricType.CPU_UTIL][
                                                1
                                            ] = True
                                        elif (
                                            measuring_unit == Unit.BYTE
                                            and device_node.device_type
                                            == DeviceType.RAM
                                        ):
                                            _, values = get_interpolated_values(
                                                raw_data.timesteps.astype("float64"),
                                                raw_data.values,
                                                events[i * 2].item(),
                                                events[i * 2 + 1].item(),
                                            )
                                            region_array_dict[MetricType.DRAM_MEM][0][  # type: ignore
                                                region_idx
                                            ][rank][i] += (np.mean(values)).astype(
                                                "float32"
                                            )
                                            region_array_dict[MetricType.DRAM_MEM][
                                                1
                                            ] = True
                                        elif (
                                            measuring_unit == Unit.BYTE
                                            and device_node.device_type
                                            == DeviceType.GPU
                                        ):
                                            _, values = get_interpolated_values(
                                                raw_data.timesteps.astype("float64"),
                                                raw_data.values,
                                                events[i * 2].item(),
                                                events[i * 2 + 1].item(),
                                            )
                                            region_array_dict[MetricType.GPU_MEM][0][  # type: ignore
                                                region_idx
                                            ][rank][i] += (np.mean(values)).astype(
                                                "float32"
                                            )
                                            region_array_dict[MetricType.GPU_MEM][1] = (
                                                True
                                            )
                                        elif measuring_unit == Unit.BYTES_PER_SECOND:
                                            _, avg_bw = process_io_data(
                                                raw_data,
                                                events[i * 2].item(),
                                                events[i * 2 + 1].item(),
                                            )
                                            match sensor_node.id.split("_"):
                                                case ["NET", "READ", *_]:
                                                    region_array_dict[
                                                        MetricType.NET_READ
                                                    ][0][region_idx][rank][i] += avg_bw  # type: ignore

                                                    region_array_dict[
                                                        MetricType.NET_READ
                                                    ][1] = True
                                                case ["NET", "WRITE", *_]:
                                                    region_array_dict[
                                                        MetricType.NET_WRITE
                                                    ][0][region_idx][rank][i] += avg_bw  # type: ignore

                                                    region_array_dict[
                                                        MetricType.NET_WRITE
                                                    ][1] = True
                                                case ["DISK", "READ", *_]:
                                                    region_array_dict[
                                                        MetricType.DISK_READ
                                                    ][0][region_idx][rank][i] += avg_bw  # type: ignore

                                                    region_array_dict[
                                                        MetricType.DISK_READ
                                                    ][1] = True
                                                case ["DISK", "WRITE", *_]:
                                                    region_array_dict[
                                                        MetricType.DISK_WRITE
                                                    ][0][region_idx][rank][i] += avg_bw  # type: ignore

                                                    region_array_dict[
                                                        MetricType.DISK_WRITE
                                                    ][1] = True

    bw_md = MetricMetaData(
        Unit.BYTES_PER_SECOND,
        Magnitude.ONE,
        np.dtype("float32"),
        np.float32(0),
        np.finfo("float32").max,
        np.float32(-1),
    )
    md_objs = {
        MetricType.CPU_UTIL: MetricMetaData(
            Unit.PERCENT,
            Magnitude.ONE,
            np.dtype("float32"),
            np.float32(0),
            np.float32(100),
            np.float32(-1),
        ),
        MetricType.DRAM_MEM: MetricMetaData(
            Unit.BYTE,
            Magnitude.ONE,
            np.dtype("uint64"),
            np.uint64(0),
            np.uint64(np.iinfo("uint64").max),
            np.uint64(0),
        ),
        MetricType.POWER: MetricMetaData(
            Unit.WATT,
            Magnitude.ONE,
            np.dtype("float32"),
            np.float32(0),
            np.float32(np.finfo("float32").max),
            np.float32(-1),
        ),
        MetricType.GPU_MEM: MetricMetaData(
            Unit.BYTE,
            Magnitude.ONE,
            np.dtype("uint64"),
            np.uint64(0),
            np.uint64(np.iinfo("uint64").max),
            np.uint64(0),
        ),
        MetricType.NET_READ: bw_md,
        MetricType.NET_WRITE: bw_md,
        MetricType.DISK_READ: bw_md,
        MetricType.DISK_WRITE: bw_md,
    }

    for region_idx, region in enumerate(regions):
        r_data_dict = {
            mtype: np.array(list(chain(*data[0][region_idx].values())))  # type: ignore
            for mtype, data in region_array_dict.items()
            if data[1]
        }

        for mtype, region_array in r_data_dict.items():
            region.metrics[mtype] = Stats(
                mtype,
                md_objs[mtype],
                region_array.sum(),
                region_array.mean(),
                region_array.std(),
                region_array.max(),
                region_array.min(),
            )


def add_run_and_runtime_info_to_region(region: Region) -> None:
    """Process run and runtime stats in region objects (in place operation).

    Parameters
    ----------
    region : Region
        Region object.
    """
    runs_per_rank = []
    runtime = []

    for rank in region.raw_data.keys():
        events = region.raw_data[rank]
        runs_per_rank.append(events.shape[0] / 2)
        for i in range(1, events.shape[0], 2):
            runtime.append(events[i] - events[i - 1])

    runs_array = np.array(runs_per_rank)
    runtime_array = np.array(runtime)

    region.runs_per_rank = Stats(
        MetricType.N_RUNS,
        MetricMetaData(
            Unit.SCALAR,
            Magnitude.ONE,
            np.dtype("float32"),
            np.float32(0),
            np.finfo("float32").max,
            np.float32(-1),
        ),
        runs_array.sum(),
        runs_array.mean(),
        runs_array.std(),
        runs_array.max(),
        runs_array.min(),
    )

    region.metrics[MetricType.RUNTIME] = Stats(
        MetricType.RUNTIME,
        MetricMetaData(
            Unit.SECOND,
            Magnitude.ONE,
            np.dtype("float64"),
            np.float64(0),
            np.finfo("float64").max,
            np.float64(-1),
        ),
        runtime_array.sum(),
        runtime_array.mean(),
        runtime_array.std(),
        runtime_array.max(),
        runtime_array.min(),
    )


def get_interpolated_values(
    t: npt.NDArray[np.floating], x: npt.NDArray[np.floating], start: Number, end: Number
) -> tuple[npt.NDArray[np.floating], npt.NDArray[np.floating]]:
    """Extract a time range out of a time series, and interpolate the values at the edges.

    Parameters
    ----------
    t : np.ndarray
        Original time steps.
    x : np.ndarray
        Original values.
    start : Number
        Start of the roi.
    end : Number
        End of the roi.

    Returns
    -------
    tuple[np.ndarray, np.ndarray]
        Tuple with the new time steps and values.
    """
    new_t = np.concatenate(
        [
            np.array([start], dtype=t.dtype),
            t[np.all([t >= start, t <= end], axis=0)],
            np.array([end], dtype=t.dtype),
        ]
    )
    new_x = np.interp(new_t, t, x)
    return new_t, new_x
