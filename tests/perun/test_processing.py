from configparser import ConfigParser
from dataclasses import asdict

import numpy as np
import pytest

from perun.data_model.data import (
    DataNode,
    LocalRegions,
    Metric,
    MetricType,
    NodeType,
    RawData,
    Stats,
)
from perun.data_model.measurement_type import Magnitude, MetricMetaData, Unit
from perun.data_model.sensor import DeviceType
from perun.processing import (
    _counter_total_and_rate,
    get_interpolated_values,
    process_data_node,
    process_energy_data,
    process_io_data,
    process_sensor_data,
)


def test_stats_fromdict_roundtrip_preserves_sum():
    # Regression: Stats.from_dict used to map "min" onto the "sum" field, losing
    # the real sum on any dict-based round-trip (json / pickle).
    from perun.data_model.data import AggregateType

    md = MetricMetaData(
        Unit.JOULE,
        Magnitude.ONE,
        np.dtype("float32"),
        np.float32(0),
        np.float32(1000),
        np.float32(-1),
    )
    stats = Stats.from_metrics(
        [
            Metric(MetricType.ENERGY, np.float32(10.0), md, agg=AggregateType.SUM),
            Metric(MetricType.ENERGY, np.float32(20.0), md, agg=AggregateType.SUM),
            Metric(MetricType.ENERGY, np.float32(30.0), md, agg=AggregateType.SUM),
        ]
    )
    assert float(stats.sum) == pytest.approx(60.0)
    assert float(stats.min) == pytest.approx(10.0)
    assert float(stats.max) == pytest.approx(30.0)

    restored = Stats.from_dict(asdict(stats))
    assert float(restored.sum) == pytest.approx(float(stats.sum))
    assert float(restored.mean) == pytest.approx(float(stats.mean))
    assert float(restored.std) == pytest.approx(float(stats.std))
    assert float(restored.min) == pytest.approx(float(stats.min))
    assert float(restored.max) == pytest.approx(float(stats.max))
    # The bug conflated sum and min; make sure they are now distinct.
    assert float(restored.sum) != float(restored.min)


@pytest.mark.parametrize(
    "deltas, t_s, series, expected_total, expected_rate",
    [
        # Uneven intervals: total over elapsed time, not the mean of the series.
        ([100.0, 500.0], [0.0, 1.0, 1.5], [100.0, 100.0, 1000.0], 600.0, 400.0),
        # No time passed: the rate is the mean of the series.
        ([10.0, 20.0], [3.0, 3.0, 3.0], [1.0, 2.0, 6.0], 30.0, 3.0),
        # Small deltas next to a large one are lost if they are summed in float32.
        ([2.0**24, 1.0, 1.0], [0.0, 1.0, 2.0, 4.0], [0.0] * 4, 2**24 + 2, 2**22 + 0.5),
    ],
)
def test_counter_total_and_rate(deltas, t_s, series, expected_total, expected_rate):
    total, rate = _counter_total_and_rate(
        np.array(deltas), np.array(t_s), np.array(series, dtype=np.float32)
    )
    assert total == expected_total
    assert rate == expected_rate
    assert total.dtype == np.float32
    assert rate.dtype == np.float32


def test_process_energy_data():
    raw_data = RawData(
        timesteps=np.array([0, 1, 2, 3, 4], dtype=np.float32),
        values=np.array([0, 10, 20, 30, 40], dtype=np.float32),
        t_md=MetricMetaData(
            Unit.SECOND,
            Magnitude.ONE,
            np.dtype("float32"),
            np.int32(0),
            np.int32(100),
            np.int32(-1),
        ),
        v_md=MetricMetaData(
            Unit.JOULE,
            Magnitude.ONE,
            np.dtype("float32"),
            np.int32(0),
            np.int32(100),
            np.int32(-1),
        ),
    )
    energy, power = process_energy_data(raw_data)
    assert energy == pytest.approx(40.0)
    assert power == pytest.approx(10.0)


def _rapl_counter_raw_data(t: list[float], joules: list[float]) -> RawData:
    """RAPL-like energy_uj counter (uint64, micro joules) for the given cumulative energy."""
    max_energy = np.uint64(262143328850)
    counter = np.array(
        [np.uint64(10_000_000_000 + round(j * 1e6)) for j in joules], dtype=np.uint64
    )
    return RawData(
        timesteps=np.array(t, dtype=np.float32),
        values=counter,
        t_md=MetricMetaData(
            Unit.SECOND,
            Magnitude.ONE,
            np.dtype("float32"),
            np.float32(0),
            np.finfo("float32").max,
            np.float32(-1),
        ),
        v_md=MetricMetaData(
            Unit.JOULE,
            Magnitude.MICRO,
            np.dtype("uint64"),
            np.uint64(0),
            max_energy,
            max_energy,
        ),
    )


@pytest.mark.parametrize(
    "t, joules",
    [
        # Power ramps up from 50 W to 300 W, the run ends 50 ms after the last sample.
        ([0, 1, 2, 2.05], [0, 50, 350, 365]),
        # Steady 300 W, then idle at 60 W for the last two seconds.
        ([0, 1, 2, 3, 4, 5, 6], [0, 300, 600, 900, 1200, 1260, 1320]),
        # Alternating 100 W / 300 W phases.
        (list(range(11)), np.cumsum([0] + [100, 300] * 5).tolist()),
    ],
)
def test_process_energy_data_counter_energy_matches_counter_delta(t, joules):
    raw_data = _rapl_counter_raw_data(t, joules)
    energy, power = process_energy_data(raw_data)
    expected = joules[-1] - joules[0]
    assert energy == pytest.approx(expected, rel=1e-5)
    assert power == pytest.approx(expected / (t[-1] - t[0]), rel=1e-5)
    assert energy.dtype == np.float32
    assert power.dtype == np.float32


def test_process_energy_data_counter_overflow():
    raw_data = _rapl_counter_raw_data([0, 1, 2], [0, 100, 300])
    max_energy = raw_data.v_md.max
    # Counter wraps around between the second and third sample.
    raw_data.values = np.array(
        [
            max_energy - np.uint64(150_000_000),
            max_energy - np.uint64(50_000_000),
            np.uint64(150_000_000),
        ],
        dtype=np.uint64,
    )
    energy, power = process_energy_data(raw_data)
    assert energy == pytest.approx(300.0, rel=1e-5)
    assert power == pytest.approx(150.0, rel=1e-5)


def test_process_energy_data_long_run_at_millisecond_sampling():
    # 100 W sampled every 1 ms, starting a day into the run: float32 timesteps
    # would round the intervals to 0 or ~8 ms there.
    n = 1000
    t_ns = 24 * 3600 * 10**9 + np.arange(n, dtype=np.int64) * 1_000_000
    raw_data = _rapl_counter_raw_data([0.0], [0.0])
    raw_data.timesteps = t_ns / 1e9
    raw_data.values = (
        np.uint64(10_000_000_000) + np.arange(n, dtype=np.uint64) * 100_000
    )

    energy, power = process_energy_data(raw_data)

    assert np.all(np.isfinite(raw_data.values))
    np.testing.assert_allclose(raw_data.values, 100.0, rtol=1e-6)
    assert energy == pytest.approx(0.1 * (n - 1), rel=1e-6)
    assert power == pytest.approx(100.0, rel=1e-6)


def test_process_energy_data_duplicate_timestamps_give_finite_power():
    raw_data = _rapl_counter_raw_data([0, 1, 1, 2], [0, 100, 100, 200])
    energy, _ = process_energy_data(raw_data)
    assert np.all(np.isfinite(raw_data.values))
    assert energy == pytest.approx(200.0, rel=1e-5)


def test_process_sensor_data_counter_energy_matches_counter_delta():
    sensor = DataNode(
        id="CPU_0",
        type=NodeType.SENSOR,
        raw_data=_rapl_counter_raw_data([0, 1, 2, 2.05], [0, 50, 350, 365]),
        device_type=DeviceType.CPU,
    )
    process_sensor_data(sensor)
    assert sensor.metrics[MetricType.ENERGY].value == pytest.approx(365.0, rel=1e-5)
    assert sensor.metrics[MetricType.CPU_ENERGY].value == pytest.approx(365.0, rel=1e-5)
    assert sensor.metrics[MetricType.POWER].value == pytest.approx(
        365.0 / 2.05, rel=1e-5
    )


def test_process_energy_data_rejects_unsupported_unit():
    # process_energy_data only supports JOULE and WATT sensors; anything else
    # should raise a clear error instead of failing with UnboundLocalError.
    raw_data = RawData(
        timesteps=np.array([0, 1, 2], dtype=np.float32),
        values=np.array([0, 10, 20], dtype=np.float32),
        t_md=MetricMetaData(
            Unit.SECOND,
            Magnitude.ONE,
            np.dtype("float32"),
            np.float32(0),
            np.float32(100),
            np.float32(-1),
        ),
        v_md=MetricMetaData(
            Unit.BYTE,
            Magnitude.ONE,
            np.dtype("float32"),
            np.float32(0),
            np.float32(100),
            np.float32(-1),
        ),
    )
    with pytest.raises(ValueError):
        process_energy_data(raw_data)


def test_process_sensor_data():
    raw_data = RawData(
        timesteps=np.array([0, 1, 2, 3, 4], dtype=np.float32),
        values=np.array([0, 10, 20, 30, 40], dtype=np.float32),
        t_md=MetricMetaData(
            Unit.SECOND,
            Magnitude.ONE,
            np.dtype("float32"),
            np.int32(0),
            np.int32(100),
            np.int32(-1),
        ),
        v_md=MetricMetaData(
            Unit.JOULE,
            Magnitude.ONE,
            np.dtype("float32"),
            np.int32(0),
            np.int32(100),
            np.int32(-1),
        ),
    )
    sensor_data = DataNode(
        id="test_node",
        type=NodeType.SENSOR,
        raw_data=raw_data,
        device_type=DeviceType.CPU,
    )
    processed_data = process_sensor_data(sensor_data)
    assert MetricType.ENERGY in processed_data.metrics
    assert MetricType.POWER in processed_data.metrics
    assert sensor_data.metrics[MetricType.ENERGY].value == pytest.approx(40.0)
    assert sensor_data.metrics[MetricType.POWER].value == pytest.approx(10.0)


def _io_raw_data(values, timesteps=None):
    """Build a RawData for a cumulative byte counter, by default sampled every second."""
    if timesteps is None:
        timesteps = np.arange(len(values))
    return RawData(
        timesteps=np.array(timesteps, dtype=np.float32),
        values=np.array(values, dtype=np.uint64),
        t_md=MetricMetaData(
            Unit.SECOND,
            Magnitude.ONE,
            np.dtype("float32"),
            np.float32(0),
            np.float32(100),
            np.float32(-1),
        ),
        v_md=MetricMetaData(
            Unit.BYTE,
            Magnitude.ONE,
            np.dtype("uint64"),
            np.uint64(0),
            np.uint64(np.iinfo("uint64").max),
            np.uint64(np.iinfo("uint64").max),
        ),
    )


def test_process_io_data_constant_rate():
    # Cumulative counter growing by 100 bytes every second -> 100 B/s bandwidth
    # and 400 bytes transferred over the 4 second window.
    raw_data = _io_raw_data([0, 100, 200, 300, 400])
    total_bytes, avg_bandwidth = process_io_data(raw_data)
    assert avg_bandwidth == pytest.approx(100.0)
    assert total_bytes == pytest.approx(400.0)


def test_process_io_data_variable_rate():
    # Non-uniform increments still yield the total bytes over the elapsed time.
    raw_data = _io_raw_data([0, 50, 250, 300])
    total_bytes, avg_bandwidth = process_io_data(raw_data)
    assert avg_bandwidth == pytest.approx(100.0)
    assert total_bytes == pytest.approx(300.0)


@pytest.mark.parametrize(
    "t, counter",
    [
        # All data is read in the first interval.
        ([0, 1, 2, 3], [0, 900, 900, 900]),
        # Burst right before the end, the run ends 50 ms after the last sample.
        ([0, 1, 2, 2.05], [0, 0, 100, 600]),
        # Counter that is already large when the run starts.
        ([0, 1, 2], [2**40, 2**40 + 1000, 2**40 + 5000]),
    ],
)
def test_process_io_data_matches_counter_delta(t, counter):
    raw_data = _io_raw_data(counter, t)
    total_bytes, avg_bandwidth = process_io_data(raw_data)
    expected = counter[-1] - counter[0]
    assert total_bytes == pytest.approx(expected, rel=1e-5)
    assert avg_bandwidth == pytest.approx(expected / (t[-1] - t[0]), rel=1e-5)
    assert total_bytes.dtype == np.float32
    assert avg_bandwidth.dtype == np.float32


def test_process_io_data_stores_counter_as_alt_values():
    # Like process_energy_data, process_io_data should keep the original cumulative
    # counter in alt_values and expose the bandwidth series as the main values.
    counter = [0, 100, 200, 300, 400]
    raw_data = _io_raw_data(counter)
    process_io_data(raw_data)

    # Original cumulative counter preserved in alt_values (in bytes).
    assert raw_data.alt_values is not None
    assert list(raw_data.alt_values) == counter
    assert raw_data.alt_v_md is not None
    assert raw_data.alt_v_md.unit == Unit.BYTE

    # Main values are now the bandwidth series (bytes per second).
    assert raw_data.v_md.unit == Unit.BYTES_PER_SECOND
    assert list(raw_data.values) == pytest.approx([100.0, 100.0, 100.0, 100.0, 100.0])


def test_process_io_data_idempotent_on_bandwidth_series():
    # A second call on an already-processed sensor (unit BYTES_PER_SECOND) must
    # not blow up and should return consistent results.
    raw_data = _io_raw_data([0, 100, 200, 300, 400])
    process_io_data(raw_data)
    total_bytes, avg_bandwidth = process_io_data(raw_data)
    assert avg_bandwidth == pytest.approx(100.0)
    assert total_bytes == pytest.approx(400.0)


@pytest.mark.parametrize(
    "device_type,sensor_id,expected_metric",
    [
        (DeviceType.NET, "NET_READ_BYTES_eth0", MetricType.NET_READ),
        (DeviceType.NET, "NET_WRITE_BYTES_eth0", MetricType.NET_WRITE),
        (DeviceType.DISK, "DISK_READ_BYTES_sda", MetricType.DISK_READ),
        (DeviceType.DISK, "DISK_WRITE_BYTES_sda", MetricType.DISK_WRITE),
    ],
)
def test_process_sensor_data_io_bandwidth(device_type, sensor_id, expected_metric):
    raw_data = _io_raw_data([0, 100, 200, 300, 400])
    sensor_data = DataNode(
        id=sensor_id,
        type=NodeType.SENSOR,
        raw_data=raw_data,
        device_type=device_type,
    )
    processed = process_sensor_data(sensor_data)

    assert expected_metric in processed.metrics
    metric = processed.metrics[expected_metric]
    # IO metrics are now reported as bandwidth in bytes per second.
    assert metric.metric_md.unit == Unit.BYTES_PER_SECOND
    assert float(metric.value) == pytest.approx(100.0)


def test_process_data_node():
    raw_data = RawData(
        timesteps=np.array([0, 1, 2, 3, 4], dtype=np.float32),
        values=np.array([0, 10, 20, 30, 40], dtype=np.float32),
        t_md=MetricMetaData(
            Unit.SECOND,
            Magnitude.ONE,
            np.dtype("float32"),
            np.int32(0),
            np.int32(100),
            np.int32(-1),
        ),
        v_md=MetricMetaData(
            Unit.JOULE,
            Magnitude.ONE,
            np.dtype("float32"),
            np.int32(0),
            np.int32(100),
            np.int32(-1),
        ),
    )
    sensor_data = DataNode(
        id="sensor_node",
        type=NodeType.SENSOR,
        raw_data=raw_data,
        device_type=DeviceType.CPU,
    )
    devcie_data = DataNode(
        id="app_node", type=NodeType.DEVICE_GROUP, nodes={"sensor": sensor_data}
    )
    config = ConfigParser()
    config.add_section("post-processing")
    config.set("post-processing", "power_overhead", "10.0")
    config.set("post-processing", "pue", "1.5")
    config.set("post-processing", "emissions_factor", "0.5")
    config.set("post-processing", "price_factor", "0.1")
    processed_data = process_data_node(devcie_data, config, force_process=True)
    print(processed_data.metrics)
    assert MetricType.ENERGY in processed_data.metrics
    assert MetricType.POWER in processed_data.metrics
    assert processed_data.metrics[MetricType.ENERGY].value == pytest.approx(40.0)
    assert processed_data.metrics[MetricType.POWER].value == pytest.approx(10.0)


def _energy_sensor(node_id: str) -> DataNode:
    """Build a processed-able energy sensor node yielding 40 J / 10 W."""
    raw_data = RawData(
        timesteps=np.array([0, 1, 2, 3, 4], dtype=np.float32),
        values=np.array([0, 10, 20, 30, 40], dtype=np.float32),
        t_md=MetricMetaData(
            Unit.SECOND,
            Magnitude.ONE,
            np.dtype("float32"),
            np.int32(0),
            np.int32(100),
            np.int32(-1),
        ),
        v_md=MetricMetaData(
            Unit.JOULE,
            Magnitude.ONE,
            np.dtype("float32"),
            np.int32(0),
            np.int32(100),
            np.int32(-1),
        ),
    )
    return DataNode(
        id=node_id,
        type=NodeType.SENSOR,
        raw_data=raw_data,
        device_type=DeviceType.CPU,
    )


def _post_processing_config() -> ConfigParser:
    config = ConfigParser()
    config.add_section("post-processing")
    config.set("post-processing", "power_overhead", "0.0")
    config.set("post-processing", "pue", "1.0")
    config.set("post-processing", "emissions_factor", "0.5")
    config.set("post-processing", "price_factor", "0.1")
    return config


@pytest.mark.parametrize(
    "device_type", [DeviceType.SYSIO, DeviceType.SOCKET, DeviceType.OTHER]
)
def test_process_data_node_skips_socket_level_device_types(device_type):
    # Group nodes describing socket-level power (SYSIO/SOCKET/OTHER) must not
    # have their child metrics aggregated up, to avoid double counting them
    # against node totals that already include CPU/RAM sensors.
    group = DataNode(
        id="group_node",
        type=NodeType.DEVICE_GROUP,
        nodes={"sensor": _energy_sensor("sensor_node")},
        device_type=device_type,
    )
    processed = process_data_node(group, _post_processing_config(), force_process=True)
    assert MetricType.ENERGY not in processed.metrics
    assert MetricType.POWER not in processed.metrics
    # The child sensor itself is still processed.
    assert MetricType.ENERGY in processed.nodes["sensor"].metrics


def test_process_data_node_aggregates_regular_device_types():
    # Sanity check contrast: a CPU device group DOES aggregate its children.
    group = DataNode(
        id="group_node",
        type=NodeType.DEVICE_GROUP,
        nodes={"sensor": _energy_sensor("sensor_node")},
        device_type=DeviceType.CPU,
    )
    processed = process_data_node(group, _post_processing_config(), force_process=True)
    assert processed.metrics[MetricType.ENERGY].value == pytest.approx(40.0)
    assert processed.metrics[MetricType.POWER].value == pytest.approx(10.0)


def test_get_interpolated_values():
    t = np.array([0, 1, 2, 3, 4], dtype=np.float32)
    x = np.array([0, 10, 20, 30, 40], dtype=np.float32)
    start, end = np.float32(1), np.float32(3.5)
    new_t, new_x = get_interpolated_values(t, x, start, end)
    assert np.array_equal(new_t, np.array([1, 1, 2, 3, 3.5], dtype=np.float32))
    assert np.array_equal(new_x, np.array([10, 10, 20, 30, 35], dtype=np.float32))


_NS = 1_000_000_000


def _watt_md(unit: Unit) -> MetricMetaData:
    return MetricMetaData(
        unit,
        Magnitude.ONE,
        np.dtype("float32"),
        np.float32(0),
        np.finfo("float32").max,
        np.float32(-1),
    )


def _host_with_power_burst(host_id: str, ranks: list[int]) -> DataNode:
    # Sensor clock starts at 0 on every host; 400 W while the region runs (2s-4s), 100 W otherwise.
    t = np.arange(0, 7, 0.5, dtype=np.float32)
    p = np.where((t >= 2) & (t <= 4), 400.0, 100.0).astype(np.float32)
    sensor = DataNode(
        id="CPU_0",
        type=NodeType.SENSOR,
        device_type=DeviceType.CPU,
        raw_data=RawData(t, p, _watt_md(Unit.SECOND), _watt_md(Unit.WATT)),
    )
    group = DataNode(
        id="cpu",
        type=NodeType.DEVICE_GROUP,
        device_type=DeviceType.CPU,
        nodes={"CPU_0": sensor},
    )
    return DataNode(
        id=host_id,
        type=NodeType.NODE,
        metadata={"mpi_ranks": ranks},
        nodes={"cpu": group},
    )


def _local_regions(hostname: str, start_ns: int, events_ns: list[int]) -> LocalRegions:
    regions = LocalRegions()
    regions.hostname = hostname
    regions.start_time_ns = start_ns
    regions._regions["train_step"] = events_ns
    return regions


def test_region_data_uses_the_clock_of_each_host():
    # perf_counter_ns counts from boot, so two hosts have unrelated clocks. Here host-b
    # has been up ~23 days longer than host-a. Both ranks run the region from 2s to
    # ~4.12s after their own start.
    start_a, start_b = 1_000 * _NS, 2_000_000 * _NS
    offsets = [2 * _NS, 4 * _NS + 123_456_789]
    regions = [
        _local_regions("host-a", start_a, [start_a + o for o in offsets]),
        _local_regions("host-b", start_b, [start_b + o for o in offsets]),
    ]

    run = DataNode(
        id="0",
        type=NodeType.RUN,
        nodes={
            "host-a": _host_with_power_burst("host-a", [0]),
            "host-b": _host_with_power_burst("host-b", [1]),
        },
    )
    run.add_region_data(regions, start_a)

    raw = run.regions["train_step"].raw_data
    np.testing.assert_allclose(raw[0], [2.0, 4.1234568], rtol=1e-6)
    np.testing.assert_allclose(raw[1], raw[0])

    process_data_node(run, _post_processing_config())
    region = run.regions["train_step"]
    runtime = region.metrics[MetricType.RUNTIME]
    assert runtime.min == pytest.approx(2.1234568, rel=1e-6)
    assert runtime.max == pytest.approx(2.1234568, rel=1e-6)
    power = region.metrics[MetricType.POWER]
    # Both ranks see the same power burst, so the per-call power must match.
    assert power.min == pytest.approx(power.max)
    assert power.min > 300


def test_region_data_ranks_on_one_host_share_the_first_rank_start_time():
    # Ranks on the same host share a clock; all of them use the start time of the
    # lowest rank on the host (the one driving the sampling subprocess).
    start = 5_000 * _NS
    regions = [
        _local_regions("host-a", start, [start + 1 * _NS, start + 2 * _NS]),
        _local_regions(
            "host-a", start + 50_000_000, [start + 3 * _NS, start + 4 * _NS]
        ),
    ]
    run = DataNode(id="0", type=NodeType.RUN)
    run.add_region_data(regions, start)

    raw = run.regions["train_step"].raw_data
    np.testing.assert_allclose(raw[0], [1.0, 2.0])
    np.testing.assert_allclose(raw[1], [3.0, 4.0])


def test_region_data_keeps_millisecond_precision_a_day_into_the_run():
    start = 10**15
    day = 24 * 3600 * _NS
    regions = [_local_regions("host-a", start, [start + day, start + day + 1_000_000])]
    run = DataNode(id="0", type=NodeType.RUN)
    run.add_region_data(regions, start)

    events = run.regions["train_step"].raw_data[0]
    assert events.dtype == np.float64
    assert events[1] - events[0] == pytest.approx(1e-3, abs=1e-9)


def test_region_data_reports_gpu_memory():
    t = np.arange(0, 7, 0.5, dtype=np.float32)
    mem_md = MetricMetaData(
        Unit.BYTE,
        Magnitude.ONE,
        np.dtype("uint64"),
        np.uint64(0),
        np.uint64(np.iinfo("uint64").max),
        np.uint64(0),
    )
    mem = np.full(t.shape, 8 * 2**30, dtype=np.uint64)
    sensor = DataNode(
        id="GPU_MEM_0",
        type=NodeType.SENSOR,
        device_type=DeviceType.GPU,
        raw_data=RawData(t, mem, _watt_md(Unit.SECOND), mem_md),
    )
    group = DataNode(
        id="gpu",
        type=NodeType.DEVICE_GROUP,
        device_type=DeviceType.GPU,
        nodes={"GPU_MEM_0": sensor},
    )
    host = DataNode(
        id="host-a",
        type=NodeType.NODE,
        metadata={"mpi_ranks": [0]},
        nodes={"gpu": group},
    )
    run = DataNode(id="0", type=NodeType.RUN, nodes={"host-a": host})
    run.add_region_data([_local_regions("host-a", 0, [2 * _NS, 4 * _NS])], 0)

    process_data_node(run, _post_processing_config())

    gpu_mem = run.regions["train_step"].metrics[MetricType.GPU_MEM]
    assert gpu_mem.mean == pytest.approx(8 * 2**30)
