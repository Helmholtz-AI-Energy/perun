"""HDF5 IO module."""

import logging
from pathlib import Path

import h5py
import numpy as np

from perun.data_model.data import (
    AggregateType,
    DataNode,
    Metric,
    MetricMetaData,
    MetricType,
    NodeType,
    RawData,
    Region,
    Stats,
)
from perun.data_model.measurement_type import Magnitude, Unit
from perun.data_model.sensor import DeviceType

log = logging.getLogger(__name__)


def export_hdf5(file_path: Path, data_node: DataNode) -> None:
    """Export perun data nodes to an HDF5 file.

    Parameters
    ----------
    file_path : Path
        Output path.
    data_node : DataNode
        Root of data node tree.
    """
    h5_file = h5py.File(file_path, "w")
    _add_node(h5_file, data_node)
    h5_file.close()


def import_hdf5(file_path: Path) -> DataNode:
    """Import DataNode from HDF5 format.

    Parameters
    ----------
    file_path : Path
        HDF5 file path.

    Returns
    -------
    DataNode
        Perun data node.

    Raises
    ------
    ValueError
        Incompatible HDF5 file.
    """
    h5_file = h5py.File(file_path, "r")
    root_entries = list(h5_file.keys())
    if len(root_entries) != 1:
        raise ValueError("Invalid number of entries in hdf5 file.")

    key = list(h5_file.keys())[0]
    root_group = h5_file[key]
    if isinstance(root_group, h5py.Group):
        return _read_node(root_group)
    else:
        raise ValueError("Invalid root level entry.")


def _add_node(h5group: h5py.Group, data_node: DataNode) -> None:
    """Write node into hdf5 file."""
    group = h5group.create_group(data_node.id)
    group.attrs["type"] = data_node.type.value

    for key, value in data_node.metadata.items():
        log.debug(f"Adding metadata {key}={value} to node {data_node.id}")
        group.attrs[key] = str(value)

    if data_node.device_type is not None:
        group.attrs["device_type"] = data_node.device_type.value

    metric_group = group.create_group("metrics")
    for metric in data_node.metrics.values():
        _add_metric(metric_group, metric)

    nodes_group = group.create_group("nodes")
    for node in data_node.nodes.values():
        _add_node(nodes_group, node)

    if data_node.raw_data is not None:
        _add_raw_data(group, data_node.raw_data)

    if data_node.regions is not None:
        _add_regions(group, data_node.regions)


def _read_node(group: h5py.Group) -> DataNode:
    """Read node from hdf5 file."""
    id = group.name.split("/")[-1]
    type = NodeType(group.attrs["type"])
    device_type = (
        DeviceType(group.attrs["device_type"]) if "device_type" in group.attrs else None
    )
    metadata = {}
    for key, value in group.attrs.items():
        if key not in ["type", "device_type"]:
            metadata[key] = value

    nodes = {}
    for key, value in group["nodes"].items():
        node = _read_node(value)
        nodes[node.id] = node

    metrics = {}
    for key, value in group["metrics"].items():
        metric = _read_metric(value)
        metrics[metric.type] = metric

    raw_data = _read_raw_data(group["raw_data"]) if "raw_data" in group else None
    regions = _read_regions(group["regions"]) if "regions" in group else None

    return DataNode(
        id=id,
        type=type,
        metadata=metadata,
        nodes=nodes,
        metrics=metrics,
        device_type=device_type,
        raw_data=raw_data,
        regions=regions,
        processed=True,
    )


def _add_metric(h5_group: h5py.Group, metric: Metric | Stats) -> None:
    """Write metric into hdf5 file."""
    metric_group = h5_group.create_group(metric.type.name)

    metadata = metric.metric_md
    _add_metric_metadata(metric_group, metadata)

    metric_group.attrs["type"] = metric.type.value
    if isinstance(metric, Metric):
        metric_group.attrs["agg_type"] = metric.agg.value
        metric_group.attrs.create("value", metric.value, dtype=metadata.dtype)
    else:
        metric_group.attrs.create("sum", metric.sum, dtype=metadata.dtype)
        metric_group.attrs.create("mean", metric.mean, dtype=metadata.dtype)
        metric_group.attrs.create("min", metric.min, dtype=metadata.dtype)
        metric_group.attrs.create("max", metric.max, dtype=metadata.dtype)
        metric_group.attrs.create("std", metric.std, dtype=metadata.dtype)


def _read_metric(group: h5py.Group) -> Metric | Stats:
    """Read metric from hdf5 file."""
    metric_md = _read_metric_metadata(group)
    if "value" in group.attrs:
        return Metric(
            type=MetricType(group.attrs["type"]),
            value=group.attrs["value"],
            metric_md=metric_md,
            agg=AggregateType(group.attrs["agg_type"]),
        )
    else:
        return Stats(
            type=MetricType(group.attrs["type"]),
            metric_md=metric_md,
            sum=group.attrs["sum"],
            mean=group.attrs["mean"],
            std=group.attrs["std"],
            min=group.attrs["min"],
            max=group.attrs["max"],
        )


def _add_metric_metadata(
    group: h5py.Group | h5py.Dataset, metadata: MetricMetaData
) -> None:
    """Write metric metadata into hdf5 file."""
    group.attrs["unit"] = metadata.unit.value
    group.attrs["mag"] = metadata.mag.value
    group.attrs["dtype"] = metadata.dtype.name  # type: ignore
    group.attrs.create("valid_min", metadata.min, dtype=metadata.dtype)
    group.attrs.create("valid_max", metadata.max, dtype=metadata.dtype)
    group.attrs.create("fill", metadata.fill, dtype=metadata.dtype)


def _read_metric_metadata(group: h5py.Group | h5py.Dataset) -> MetricMetaData:
    """Read metric metadata form into hdf5 file."""
    dtype = np.dtype(group.attrs["dtype"])
    return MetricMetaData(
        unit=Unit(group.attrs["unit"]),
        mag=Magnitude(group.attrs["mag"]),
        dtype=dtype,
        min=group.attrs["valid_min"],
        max=group.attrs["valid_max"],
        fill=group.attrs["fill"],
    )


def _add_raw_data(h5_group: h5py.Group, raw_data: RawData) -> None:
    """Write raw data into hdf5 file."""
    raw_data_group = h5_group.create_group("raw_data")

    timestep_ds = raw_data_group.create_dataset("timesteps", data=raw_data.timesteps)
    _add_metric_metadata(timestep_ds, raw_data.t_md)

    values_ds = raw_data_group.create_dataset("values", data=raw_data.values)
    _add_metric_metadata(values_ds, raw_data.v_md)

    if raw_data.alt_values is not None and raw_data.alt_v_md is not None:
        alt_values_ds = raw_data_group.create_dataset(
            "alt_values", data=raw_data.alt_values
        )
        _add_metric_metadata(alt_values_ds, raw_data.alt_v_md)


def _read_raw_data(group: h5py.Group) -> RawData:
    """Read raw data from into hdf5."""
    timesteps_ds: h5py.Dataset = group["timesteps"]
    values_ds: h5py.Dataset = group["values"]
    t_md = _read_metric_metadata(timesteps_ds)
    v_md = _read_metric_metadata(values_ds)

    alt_values_ds: h5py.Dataset | None = (
        group["alt_values"] if "alt_values" in group else None
    )
    alt_v_md: MetricMetaData | None = (
        _read_metric_metadata(alt_values_ds) if alt_values_ds is not None else None
    )
    return RawData(
        timesteps=timesteps_ds[:],
        values=values_ds[:],
        alt_values=alt_values_ds[:] if alt_values_ds else None,
        t_md=t_md,
        v_md=v_md,
        alt_v_md=alt_v_md,
    )


def _add_regions(h5_group: h5py.Group, regions: dict[str, Region]) -> None:
    regions_group: h5py.Group = h5_group.create_group("regions")
    for region in regions.values():
        _add_region(regions_group, region)


def _add_region(h5_group: h5py.Group, region: Region) -> None:
    region_group = h5_group.create_group(region.id)
    region_group.attrs["id"] = region.id
    region_group.attrs["processed"] = region.processed

    region_metrics = region_group.create_group("metrics")
    _add_metric(region_group, region.runs_per_rank)  # ty: ignore[invalid-argument-type]
    for metric_type, stat in region.metrics.items():
        _add_metric(region_metrics, stat)
    raw_data_group = region_group.create_group("raw_data")
    for rank, data in region.raw_data.items():
        raw_data_group.create_dataset(str(rank), data=data)


def _read_regions(group: h5py.Group) -> dict[str, Region]:
    regions_dict: dict[str, Region] = {}
    for key, region_group in group.items():
        regions_dict[key] = _read_region(region_group)
    return regions_dict


def _read_region(group: h5py.Group) -> Region:
    region_obj = Region()
    region_obj.id = group.attrs["id"]
    region_obj.processed = group.attrs["processed"]

    for metric_group in group["metrics"].values():
        stat: Stats = _read_metric(metric_group)  # ty: ignore[invalid-assignment]
        region_obj.metrics[stat.type] = stat
    region_obj.runs_per_rank = _read_metric(group["N_RUNS"])  # ty: ignore[invalid-assignment]

    raw_data_group = group["raw_data"]
    region_obj.raw_data = {}
    for key, data in raw_data_group.items():
        region_obj.raw_data[int(key)] = data[:]

    return region_obj
