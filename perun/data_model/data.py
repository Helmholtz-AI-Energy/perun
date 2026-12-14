"""Storage Module."""

import dataclasses
import enum
import logging
import platform
import time
from dataclasses import asdict
from typing import Any, Self

import numpy as np
import numpy.typing as npt

from perun.data_model.measurement_type import MetricMetaData, Number
from perun.data_model.sensor import DeviceType

log = logging.getLogger(__name__)


class NodeType(enum.Enum):
    """DataNode type enum."""

    APP = enum.auto()
    MULTI_RUN = enum.auto()
    RUN = enum.auto()
    NODE = enum.auto()
    DEVICE_GROUP = enum.auto()
    SENSOR = enum.auto()


class MetricType(enum.StrEnum):
    """Metric Type enum."""

    RUNTIME = "runtime"
    POWER = "power"
    CPU_POWER = "cpu_power"
    GPU_POWER = "gpu_power"
    DRAM_POWER = "dram_power"
    OTHER_POWER = "other_power"
    CPU_UTIL = "cpu_util"
    GPU_UTIL = "gpu_util"
    OTHER_UTIL = "other_util"
    DRAM_MEM = "dram_mem"
    GPU_MEM = "gpu_mem"
    NET_READ = "net_read"
    NET_WRITE = "net_write"
    DISK_READ = "disk_read"
    DISK_WRITE = "disk_write"
    ENERGY = "energy"
    CPU_ENERGY = "cpu_energy"
    GPU_ENERGY = "gpu_energy"
    DRAM_ENERGY = "dram_energy"
    OTHER_ENERGY = "other_energy"
    OTHER_MEM = "other_memory"
    CPU_CLOCK = "cpu_clock"
    GPU_CLOCK = "gpu_clock"
    N_RUNS = "n_runs"
    MONEY = "money"
    CO2 = "co2"

    def __repr__(self) -> str:
        """Return string representation of MetricType."""
        return self.value

    @classmethod
    def from_string(cls, value: str) -> Self:
        """Create MetricType from string.

        Parameters
        ----------
        value : str
            MetricType value.

        Returns
        -------
        MetricType
            MetricType object.
        """
        return cls(value)


class AggregateType(enum.StrEnum):
    """Types of data aggregation."""

    SUM = "sum"
    MEAN = "mean"
    MAX = "max"
    MIN = "min"


@dataclasses.dataclass
class Metric:
    """Struct with resulting metrics and the metadata."""

    type: MetricType
    value: Number
    metric_md: MetricMetaData
    agg: AggregateType

    @classmethod
    def from_dict(cls, metric_dict: dict[str, Any]) -> Self:
        """Create Metric object from a dictionary.

        Parameters
        ----------
        metric_dict : dict[str, Any]
            Metric dictionary.

        Returns
        -------
        Metric
            Metric object.
        """
        return cls(
            MetricType(metric_dict["type"]),
            np.float32(metric_dict["value"]),
            MetricMetaData.from_dict(metric_dict["metric_md"]),
            AggregateType(metric_dict["agg"]),
        )

    def copy(self) -> Self:
        """Create copy metric object.

        Returns
        -------
        _type_
            Copy of object.
        """
        return type(self)(
            MetricType(self.type.value),
            self.value,
            self.metric_md.copy(),
            AggregateType(self.agg.value),
        )


@dataclasses.dataclass
class Stats:
    """Collects statistics based on multiple metrics of the same type."""

    type: MetricType
    metric_md: MetricMetaData
    sum: Number
    mean: Number
    std: Number
    max: Number
    min: Number

    @classmethod
    def from_metrics(cls, metrics: list[Metric]) -> Self:
        """Create stats object from list of metrics with the same type.

        Parameters
        ----------
        metrics : list[Metric]
            List of metrics with  the same type.

        Returns
        -------
        Stats
            Stats object.

        Raises
        ------
        Exception
            If metrics are not from the same type.
        """
        type = metrics[0].type
        metric_md = metrics[0].metric_md

        for m in metrics:
            if m.type != type:
                log.error("Metrics given to Stats class do not match")
                raise Exception("Metrics type don't match. Invalid Stats")

        values = np.array([metric.value for metric in metrics])
        sum = values.sum()
        mean = values.mean()
        std = values.std()
        max = values.max()
        min = values.min()
        return cls(type, metric_md, sum, mean, std, max, min)

    @property
    def value(self) -> Number:
        """Value property (mean).

        For compatibility with Metric dataclass.

        Returns
        -------
        Number
            Return the mean value of the stats object.
        """
        return self.mean

    @value.setter
    def value(self, n_value: Number) -> None:
        """Set the mean value of the stats object.

        Parameters
        ----------
        n_value : Number
            New mean value.
        """
        self.mean = n_value

    @classmethod
    def from_dict(cls, stats_dict: dict[str, Any]) -> Self:
        """Create Stats object from a dictionary.

        Parameters
        ----------
        stats_dict : dict[str, Any]
            Stats dictionary.

        Returns
        -------
        Stats
            Stats object.
        """
        return cls(
            MetricType(stats_dict["type"]),
            MetricMetaData.from_dict(stats_dict["metric_md"]),
            stats_dict["sum"],
            stats_dict["mean"],
            stats_dict["std"],
            stats_dict["max"],
            stats_dict["min"],
        )


@dataclasses.dataclass
class RawData:
    """Contains timesteps and recorded values from sensors, including information on the values."""

    timesteps: npt.NDArray[np.floating]
    values: npt.NDArray[np.floating | np.integer]
    t_md: MetricMetaData
    v_md: MetricMetaData
    alt_values: npt.NDArray[np.floating | np.integer] | None = None
    alt_v_md: MetricMetaData | None = None

    @classmethod
    def from_dict(cls, raw_data_dict: dict[str, Any]) -> Self:
        """Create RawData object from a dictionary.

        Parameters
        ----------
        raw_data_dict : Dict
            Dictionary with same keys as RawData object.

        Returns
        -------
        _type_
            RawData object.
        """
        t_md = MetricMetaData.from_dict(raw_data_dict["t_md"])
        v_md = MetricMetaData.from_dict(raw_data_dict["v_md"])
        alt_v_md = (
            MetricMetaData.from_dict(raw_data_dict["alt_v_md"])
            if raw_data_dict.get("alt_v_md") is not None
            else None
        )
        alt_v_dtype = alt_v_md.dtype if alt_v_md else None
        return cls(
            timesteps=np.array(raw_data_dict["timesteps"], dtype=t_md.dtype),
            values=np.array(raw_data_dict["values"], dtype=v_md.dtype),
            alt_values=(
                np.array(raw_data_dict["alt_values"], dtype=alt_v_dtype)
                if raw_data_dict.get("alt_values") is not None
                else None
            ),
            t_md=t_md,
            v_md=v_md,
            alt_v_md=alt_v_md,
        )


class LocalRegions:
    """Stores local region data while an application is being monitored.

    Parameters
    ----------
    start_time_ns : int | None, optional
        Local ``time.perf_counter_ns`` value at the start of the monitored run, by default None.
    """

    def __init__(self, start_time_ns: int | None = None) -> None:
        self._regions: dict[str, list[int]] = {}
        # ``time.perf_counter_ns`` is a per-host monotonic clock with an arbitrary
        # reference point (time since boot on Linux). Event timestamps are only
        # comparable with timestamps taken on the same host, so keep track of the
        # host and of the local start time of the monitored run.
        self.hostname: str = platform.node()
        self.start_time_ns: int | None = start_time_ns

    def add_event(self, region_name: str) -> None:
        """Mark a new event for the named region.

        Parameters
        ----------
        region_name : str
            Region to mark the event from.
        """
        if region_name not in self._regions:
            self._regions[region_name] = []

        self._regions[region_name].append(time.perf_counter_ns())

    def is_empty(self) -> bool:
        """Check if there are any regions marked.

        Returns
        -------
        bool
            True if there are no regions marked.
        """
        return len(self._regions.keys()) == 0

    def __str__(self) -> str:
        """Return string representation of LocalRegions object."""
        return str(self._regions)


@dataclasses.dataclass
class Region:
    """Stores region data from all MPI ranks.

    For each marked region (decorated function), an numpy array with timestamps indicating function starts and ends.
    """

    id: str = ""
    raw_data: dict[int, npt.NDArray[np.floating]] = dataclasses.field(
        default_factory=dict
    )
    runs_per_rank: Stats | None = None
    metrics: dict[MetricType, Stats] = dataclasses.field(default_factory=dict)
    processed: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Convert regions to a python dictionary.

        Returns
        -------
        dict[str, dict[int, npt.NDArray[np.floating]]]
            Dictionary with region data.
        """
        result: dict[str, Any] = {
            "id": self.id,
            "raw_data": self.raw_data,
            "processed": self.processed,
        }

        result["runs_per_rank"] = (
            asdict(self.runs_per_rank) if self.runs_per_rank else None
        )
        result["metrics"] = [asdict(metric) for metric in self.metrics.values()]

        return result

    @classmethod
    def from_dict(cls, region_dictionary: dict[str, Any]) -> Self:
        """Create Regions object from a dictionary.

        Parameters
        ----------
        region_dictionary : dict[str, Any]
            Region dictionary.

        Returns
        -------
        Region
            Region object.
        """
        region_obj = cls()
        region_obj.id = region_dictionary["id"]
        # JSON object keys are strings, and the event arrays come back as lists.
        region_obj.raw_data = {
            int(rank): np.asarray(events, dtype="float32")
            for rank, events in region_dictionary["raw_data"].items()
        }
        # Files written before ``processed`` was serialized only carry metrics
        # for processed regions.
        region_obj.processed = region_dictionary.get(
            "processed", bool(region_dictionary.get("metrics"))
        )
        if region_dictionary.get("runs_per_rank"):
            region_obj.runs_per_rank = Stats.from_dict(
                region_dictionary["runs_per_rank"]
            )
        if region_obj.processed:
            region_obj.metrics = {
                MetricType(metric["type"]): Stats.from_dict(metric)
                for metric in region_dictionary["metrics"]
            }
        return region_obj


class DataNode:
    """Recursive data structure that contains all the information of a monitored application.

    Parameters
    ----------
    id : str
        Node id.
    type : NodeType
        Node type.
    metadata : Dict
        Node metadata.
    nodes : dict[str, Any] | None, optional
        Children nodes, by default None.
    metrics : dict[MetricType, Metric | Stats] | None, optional
        Node metrics, by default None.
    device_type : DeviceType | None, optional
        Node device type, only relevant for leaf nodes, by default None.
    raw_data : RawData | None, optional
        Raw data object, only relevant for leaf nodes, by default None.
    regions : dict[str, Region] | None, optional
        Dictionary containing region event data, by default None.
    processed : bool, optional
        Marks if the node has been processed, by default False.
    """

    def __init__(
        self,
        id: str,
        type: NodeType,
        metadata: dict[str, Any] = {},
        nodes: dict[str, Any] | None = None,
        metrics: dict[MetricType, Metric | Stats] | None = None,
        device_type: DeviceType | None = None,
        raw_data: RawData | None = None,
        regions: dict[str, Region] | None = None,
        processed: bool = False,
    ) -> None:
        """Perun DataNode."""
        self.id = id
        self.type = type
        self.metadata: dict[str, Any] = metadata
        self.nodes: dict[str, Any] = nodes if nodes else {}
        self.metrics: dict[MetricType, Metric | Stats] = metrics if metrics else {}
        self.device_type: DeviceType | None = device_type
        self.raw_data: RawData | None = raw_data
        self.regions: dict[str, Region] | None = regions
        self.processed = processed

    def add_region_data(
        self, local_regions: list[LocalRegions], start_time: int
    ) -> None:
        """Add region information to to data node.

        Parameters
        ----------
        local_regions : list[LocalRegions]
            Gathered local regions from all MPI ranks.
        start_time : int
            'Official' start time of the run, from the clock of the gathering rank. Only used for
            region data that does not carry its own host and start time.

        Notes
        -----
        Event timestamps come from ``time.perf_counter_ns``, which is only meaningful on the host
        it was read on. The events of every rank are made relative to the start time recorded by
        the lowest rank on the same host, which is the rank that drives the sampling subprocess of
        that host, so they share a time base with that host's sensor data.
        """
        self.regions = {}
        log.debug(f"Local regions: {local_regions}")

        host_start_time: dict[str, int] = {}
        for l_region in local_regions:
            if l_region.start_time_ns is not None:
                host_start_time.setdefault(l_region.hostname, l_region.start_time_ns)

        for rank, l_region in enumerate(local_regions):
            if not l_region.is_empty():
                reference = host_start_time.get(l_region.hostname, start_time)
                for region_name, data in l_region._regions.items():
                    if region_name not in self.regions:
                        r = Region()
                        r.id = region_name
                        self.regions[region_name] = r

                    t_s = np.array(data, dtype=np.int64)
                    t_s -= reference
                    t_s = t_s.astype("float32")
                    t_s *= 1e-9
                    self.regions[region_name].raw_data[rank] = t_s

    def to_dict(self, include_raw_data: bool = True) -> dict[str, Any]:
        """Transform object to dictionary.

        Parameters
        ----------
        include_raw_data : bool, optional
            Include the raw data of the node, by default True.

        Returns
        -------
        dict[str, Any]
            Dictionary representation of the node.
        """
        results_dict = {
            "id": self.id,
            "type": self.type.value,
            "metadata": self.metadata,
            "metrics": {
                type.value: dataclasses.asdict(metric)
                for type, metric in self.metrics.items()
            },
            "regions": (
                {
                    region_name: region.to_dict()
                    for region_name, region in self.regions.items()
                }
                if self.regions
                else None
            ),
            "deviceType": self.device_type,
            "processed": self.processed,
        }
        results_dict["nodes"] = {
            key: value.to_dict(include_raw_data) for key, value in self.nodes.items()
        }

        if include_raw_data and self.raw_data:
            results_dict["raw_data"] = dataclasses.asdict(self.raw_data)

        return results_dict

    @classmethod
    def from_dict(cls, results_dict: dict[str, Any]) -> Self:
        """Create data_node from python dictionary.

        Parameters
        ----------
        results_dict : Dict
            Dictionary with data node attributes.

        Returns
        -------
        _type_
            DataNode object.
        """
        type = NodeType(results_dict["type"])
        nodes_dict = results_dict["nodes"]
        # Files written by older versions wrap the children in a one element list.
        if isinstance(nodes_dict, list):
            nodes_dict = nodes_dict[0] if nodes_dict else {}
        new_results = cls(
            id=results_dict["id"],
            type=type,
            metadata=results_dict["metadata"],
            nodes={key: DataNode.from_dict(node) for key, node in nodes_dict.items()},
            processed=results_dict["processed"],
        )
        if results_dict.get("deviceType") is not None:
            new_results.device_type = DeviceType(results_dict["deviceType"])

        if results_dict.get("metrics"):
            # APP and MULTI_RUN nodes store Stats, every other node stores Metric.
            new_results.metrics = {
                MetricType(type): (
                    Stats.from_dict(metric_dict)
                    if "sum" in metric_dict
                    else Metric.from_dict(metric_dict)
                )
                for type, metric_dict in results_dict["metrics"].items()
            }
        if results_dict.get("raw_data") is not None:
            new_results.raw_data = RawData.from_dict(results_dict["raw_data"])

        if results_dict.get("regions"):
            new_results.regions = {
                region_name: Region.from_dict(region_dict)
                for region_name, region_dict in results_dict["regions"].items()
            }

        return new_results
