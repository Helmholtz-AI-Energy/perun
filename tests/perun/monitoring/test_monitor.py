"""Tests for the perun monitor."""

import numpy as np

from perun.comm import Comm
from perun.data_model.data import LocalRegions, MetricType
from perun.monitoring.application import Application
from perun.monitoring.monitor import PerunMonitor


def _monitor(config) -> PerunMonitor:
    app = Application("true", config, is_binary=True)
    return PerunMonitor(app, Comm(), {}, {}, {}, config)


def test_binary_app_without_sensors_reports_float64_runtime(default_config):
    _, run, _ = _monitor(default_config)._run_binary_app("0")

    runtime = next(iter(run.nodes.values())).metrics[MetricType.RUNTIME]
    assert runtime.metric_md.dtype == np.float64
    assert runtime.value.dtype == np.float64


def test_run_without_data_reports_float64_runtime(default_config):
    monitor = _monitor(default_config)
    monitor.local_regions = LocalRegions()

    run = monitor._process_single_run("0", 0, 86_400_000_000_001)

    runtime = run.metrics[MetricType.RUNTIME]
    assert runtime.metric_md.dtype == np.float64
    assert runtime.value == 86_400.000_000_001
