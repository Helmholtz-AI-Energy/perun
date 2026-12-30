"""Bench io module."""

import json
import logging
import pprint as pp

import numpy as np

from perun.data_model.data import DataNode, MetricType, Stats
from perun.data_model.measurement_type import Magnitude, MetricMetaData
from perun.io.text_report import (
    DEFAULT_REGION_METRICS,
    DEFAULT_TABLE_METRICS,
    _parse_group_by,
    _parse_metric_list,
    _parse_stats_list,
)
from perun.io.util import NumpyEncoder, get_t_factor_mag, raw_metric_stats
from perun.processing import Number

log = logging.getLogger(__name__)


def _bench_unit_factor(
    metric_md: MetricMetaData, bench_units: dict[str, Magnitude], ref_value: Number
) -> tuple[float, Magnitude]:
    """Resolve the scaling factor and magnitude for a bench entry."""
    if metric_md.unit.name in bench_units:
        mag = bench_units[metric_md.unit.name]
        return mag.value / metric_md.mag.value, mag
    return get_t_factor_mag(ref_value, metric_md)


def export_bench(data_node: DataNode, mr_id: str) -> str:
    """Export data node to json format based on the github continuous benchmark action.

    https://github.com/benchmark-action/github-action-benchmark

    Parameters
    ----------
    data_node : DataNode
        Data Node.
    mr_id : str
        MULTI_RUN node to get data from.

    Returns
    -------
    str
        Json string with benchmark data.
    """
    metric_dict = []
    mr_node = data_node.nodes[mr_id]

    # Metric/stat/grouping selection is shared with the text report and parsed
    # leniently so a typo or missing option never breaks report generation.
    script_metrics = _parse_metric_list(
        mr_node.metadata.get("benchmarking.metrics"), DEFAULT_TABLE_METRICS
    )
    metric_stats = _parse_stats_list(mr_node.metadata.get("benchmarking.metric_stats"))
    group_by = _parse_group_by(mr_node.metadata.get("benchmarking.group_by"))

    bench_units: dict[str, Magnitude] = {
        "JOULE": Magnitude.from_symbol(mr_node.metadata["benchmarking.units.joule"]),
        "SECOND": Magnitude.from_symbol(mr_node.metadata["benchmarking.units.second"]),
        "WATT": Magnitude.from_symbol(mr_node.metadata["benchmarking.units.watt"]),
        "PERCENT": Magnitude.from_symbol(
            mr_node.metadata["benchmarking.units.percent"]
        ),
        "BYTE": Magnitude.from_symbol(mr_node.metadata["benchmarking.units.byte"]),
    }

    log.debug(pp.pformat(bench_units))

    for metric_type, metric in mr_node.metrics.items():
        if metric_type in script_metrics:
            metric_md: MetricMetaData = metric.metric_md
            if metric_md.unit.name in bench_units:
                mag = bench_units[metric_md.unit.name]
                old_mag = metric_md.mag
                tfactor = mag.value / old_mag.value
            else:
                tfactor, mag = get_t_factor_mag(metric.value, metric_md)

            if isinstance(metric, Stats):
                metric_dict.append(
                    {
                        "name": f"{data_node.id}_{mr_node.id} - {metric_type.name}",
                        "unit": f"{mag.symbol}{metric_md.unit.symbol}",
                        "value": metric.mean / tfactor,
                        "range": metric.std / tfactor,
                    }
                )
            else:
                metric_dict.append(
                    {
                        "name": f"{data_node.id}_{mr_node.id} - {metric_type.name}",
                        "unit": f"{mag.symbol}{metric_md.unit.symbol}",
                        "value": metric.value / tfactor,
                    }
                )

    # Optional per-device breakdown with min / max taken from the raw sensor
    # time-series. Emitted as additional benchmark entries so downstream tooling
    # can track them individually.
    if group_by == "device" and metric_stats != ["avg"]:
        _append_device_stats(
            metric_dict, data_node, mr_node, script_metrics, metric_stats, bench_units
        )

    region_data: dict[str, dict[str, tuple[list[int | float], MetricMetaData]]] = {}
    if len(mr_node.nodes) > 1:
        log.info(
            "When generating benchmarks for regions, it is preferable to if each function only runs a single time."
        )

    region_metrics = _parse_metric_list(
        mr_node.metadata.get("benchmarking.region_metrics"), DEFAULT_REGION_METRICS
    )

    for run_node in mr_node.nodes.values():
        if run_node.regions:
            for region_name, region in run_node.regions.items():
                if region_name not in region_data:
                    region_data[region_name] = {
                        metric_type.name: (
                            [stats.mean],
                            stats.metric_md,
                        )
                        for metric_type, stats in region.metrics.items()
                        if metric_type in region_metrics
                    }
                else:
                    for metric_type, stats in region.metrics.items():
                        if metric_type in region_metrics:
                            region_data[region_name][metric_type.name][0].append(
                                stats.mean
                            )

    for region_name, region in region_data.items():
        for metric_name, data in region.items():
            values = data[0]
            metadata = data[1]
            if len(values) > 1:
                mean = np.mean(values)
                std = np.std(values)
                if metadata.unit.name in bench_units:
                    mag = bench_units[metadata.unit.name]
                    old_mag = metadata.mag
                    tfactor = mag.value / old_mag.value
                else:
                    tfactor, mag = get_t_factor_mag(mean, metadata)
                metric_dict.append(
                    {
                        "name": f"{region_name}_{mr_id} - {metric_name}",
                        "unit": f"{mag.symbol}{metadata.unit.symbol}",
                        "value": mean / tfactor,
                        "range": std / tfactor,
                    }
                )
            else:
                value = values[0]
                if metadata.unit.name in bench_units:
                    mag = bench_units[metadata.unit.name]
                    old_mag = metadata.mag
                    tfactor = mag.value / old_mag.value
                else:
                    tfactor, mag = get_t_factor_mag(value, metadata)

                metric_dict.append(
                    {
                        "name": f"{region_name}_{mr_id} - {metric_name}",
                        "unit": f"{mag.symbol}{metadata.unit.symbol}",
                        "value": value / tfactor,
                    }
                )

    log.debug(pp.pformat(metric_dict))

    return json.dumps(metric_dict, indent=4, cls=NumpyEncoder)


def _append_device_stats(
    metric_dict: list,
    data_node: DataNode,
    mr_node: DataNode,
    script_metrics: list[MetricType],
    metric_stats: list[str],
    bench_units: dict[str, Magnitude],
) -> None:
    """Append per-device min/max/avg benchmark entries from raw sensor data.

    For every host and device group in each run, min and max are computed
    directly from the underlying sensor time-series (see
    :func:`perun.io.util.raw_metric_stats`) and avg is the group's aggregated
    metric, as in the text report. They are emitted as individual benchmark
    entries named ``<app>_<mr> - <host>/<device> <METRIC> (<stat>)``.
    """
    want_min = "min" in metric_stats
    want_max = "max" in metric_stats
    want_avg = "avg" in metric_stats

    for run_node in mr_node.nodes.values():
        for host_node in run_node.nodes.values():
            for device_group in host_node.nodes.values():
                for metric_type in script_metrics:
                    raw_stats = raw_metric_stats(device_group, metric_type)
                    if raw_stats is None:
                        continue
                    r_min, r_mean, r_max, r_md = raw_stats
                    tfactor, mag = _bench_unit_factor(r_md, bench_units, r_mean)
                    unit_str = f"{mag.symbol}{r_md.unit.symbol}"
                    prefix = (
                        f"{data_node.id}_{mr_node.id} - "
                        f"{host_node.id}/{device_group.id} {metric_type.name}"
                    )
                    # Like the text report, the average is the aggregated metric
                    # of the group (e.g. energy / elapsed time for energy
                    # counters), not the mean of the derived power series.
                    if want_avg and metric_type in device_group.metrics:
                        m = device_group.metrics[metric_type]
                        avg_value = m.value * (m.metric_md.mag.value / r_md.mag.value)
                        metric_dict.append(
                            {
                                "name": f"{prefix} (avg)",
                                "unit": unit_str,
                                "value": avg_value / tfactor,
                            }
                        )
                    if want_min:
                        metric_dict.append(
                            {
                                "name": f"{prefix} (min)",
                                "unit": unit_str,
                                "value": r_min / tfactor,
                            }
                        )
                    if want_max:
                        metric_dict.append(
                            {
                                "name": f"{prefix} (max)",
                                "unit": unit_str,
                                "value": r_max / tfactor,
                            }
                        )
