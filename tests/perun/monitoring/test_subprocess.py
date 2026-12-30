"""Tests for the perun monitoring subprocess helpers."""

import logging

import numpy as np

from perun.data_model.measurement_type import Magnitude, MetricMetaData, Unit
from perun.data_model.sensor import DeviceType, Sensor
from perun.monitoring.subprocess import _warn_on_slow_read, create_node, prep_sensors


def test_warn_on_slow_read_emits_warning(caplog):
    # A read slower than the sampling period should trigger a warning that
    # points the user towards sensor/backend filtering.
    with caplog.at_level(logging.WARNING, logger="perun.monitoring.subprocess"):
        warned = _warn_on_slow_read(delta=2.0, sampling_period=1.0, warned=False)

    assert warned is True
    assert len(caplog.records) == 1
    message = caplog.records[0].getMessage()
    assert "longer than the sampling" in message
    assert "exclude_sensors" in message
    assert "--exclude-sensors" in message


def test_warn_on_slow_read_no_warning_when_fast(caplog):
    # A read faster than the sampling period should not warn.
    with caplog.at_level(logging.WARNING, logger="perun.monitoring.subprocess"):
        warned = _warn_on_slow_read(delta=0.1, sampling_period=1.0, warned=False)

    assert warned is False
    assert len(caplog.records) == 0


def test_warn_on_slow_read_only_warns_once(caplog):
    # Once warned, subsequent slow reads must not repeat the warning.
    with caplog.at_level(logging.WARNING, logger="perun.monitoring.subprocess"):
        warned = _warn_on_slow_read(delta=2.0, sampling_period=1.0, warned=True)

    assert warned is True
    assert len(caplog.records) == 0


def test_create_node_keeps_millisecond_spacing_a_day_into_the_run(default_config):
    t_md, _ = prep_sensors({}, {})
    watt_md = MetricMetaData(
        Unit.WATT,
        Magnitude.ONE,
        np.dtype("float32"),
        np.float32(0),
        np.finfo("float32").max,
        np.float32(-1),
    )
    sensor = Sensor("CPU_0", DeviceType.NODE, {}, watt_md, lambda: 0)
    # perf_counter_ns is large; float32 would round these to ~8 ms after 24 h.
    start_ns = 10**15
    day_ns = 24 * 3600 * 10**9
    timesteps = [start_ns] + [start_ns + day_ns + i * 1_000_000 for i in range(10)]

    host = create_node(timesteps, t_md, [[100.0] * 11], [sensor], default_config)

    raw = host.nodes["CPU_0"].raw_data
    assert t_md.dtype == np.float64
    assert raw.timesteps.dtype == np.float64
    np.testing.assert_allclose(np.diff(raw.timesteps[1:]), 1e-3, rtol=0, atol=1e-9)
