"""Tests for the perun monitoring subprocess helpers."""

import logging

from perun.monitoring.subprocess import _warn_on_slow_read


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


def test_subprocess_starts_sampling_when_start_event_is_set(monkeypatch):
    # The monitored application starts right after start_event is set, so the
    # first sample must be taken right away, not after the idle poll interval.
    # Otherwise the beginning of every run is missing from the sensor data.
    import queue
    import threading
    import time

    import numpy as np

    from perun.configuration import config
    from perun.data_model.measurement_type import Magnitude, MetricMetaData, Unit
    from perun.data_model.sensor import DeviceType, Sensor
    from perun.monitoring import subprocess as sp

    sensor = Sensor(
        "RAM_USAGE",
        DeviceType.RAM,
        {},
        MetricMetaData(
            Unit.BYTE,
            Magnitude.ONE,
            np.dtype("uint64"),
            np.uint64(0),
            np.uint64(2**40),
            np.uint64(0),
        ),
        lambda: np.uint64(1024),
    )

    class _FakeBackend:
        id = "fake"

        def get_sensors(self, device_list):
            return [sensor]

    monkeypatch.setattr(sp, "available_backends", {"fake": _FakeBackend})

    results: queue.Queue = queue.Queue()
    ready, start, stop, close = (threading.Event() for _ in range(4))
    sampling_period = 4.0
    worker = threading.Thread(
        target=sp.perun_subprocess,
        args=(
            results,
            0,
            {"RAM_USAGE": ("fake", DeviceType.RAM, Unit.BYTE)},
            config,
            ready,
            start,
            stop,
            close,
            sampling_period,
            {},
        ),
        daemon=True,
    )
    worker.start()
    try:
        assert ready.wait(10)
        app_runtime = 0.5
        start.set()
        time.sleep(app_runtime)
        stop.set()
        host_node = results.get(timeout=10)
    finally:
        close.set()
        worker.join(10)

    sensor_node = host_node.nodes[DeviceType.RAM.value].nodes["RAM_USAGE"]
    # The sensor series must cover (nearly) the whole run.
    assert sensor_node.raw_data.timesteps[-1] >= 0.8 * app_runtime
