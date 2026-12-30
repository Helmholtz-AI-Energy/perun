"""Unit tests for the psutil backend.

``psutil`` is a hard dependency of perun and is always importable, so these
tests exercise the real backend and only patch the individual ``psutil``
functions where a deterministic reading is required.
"""

from types import SimpleNamespace

import numpy as np
import pytest

import perun.backend.psutil as psutil_backend
from perun.backend.psutil import PSUTILBackend
from perun.data_model.measurement_type import Unit
from perun.data_model.sensor import DeviceType


@pytest.fixture()
def backend(setup_cleanup):
    """Return a fresh PSUTILBackend instance (singletons reset by fixture)."""
    return PSUTILBackend()


def test_metadata_contains_source(backend):
    assert "source" in backend.metadata
    assert backend.metadata["source"].startswith("psutil")


def test_available_sensors_shape(backend):
    sensors = backend.available_sensors()
    assert isinstance(sensors, dict)
    assert len(sensors) > 0
    for sensor_id, meta in sensors.items():
        # (backend_id, DeviceType, Unit)
        assert meta[0] == backend.id
        assert isinstance(meta[1], DeviceType)
        assert isinstance(meta[2], Unit)


def test_ram_and_cpu_sensors_present(backend):
    sensors = backend.available_sensors()
    assert "RAM_USAGE" in sensors
    assert any(s.startswith("CPU_USAGE_") for s in sensors)


def test_get_sensors_returns_requested(backend):
    available = set(backend.available_sensors().keys())
    requested = {s for s in available if s == "RAM_USAGE" or s.startswith("CPU_USAGE_")}
    sensors = backend.get_sensors(requested)
    returned_ids = {s.id for s in sensors}
    assert returned_ids == requested


def test_ram_sensor_reads_uint64(backend):
    (sensor,) = backend.get_sensors({"RAM_USAGE"})
    assert sensor.type == DeviceType.RAM
    assert sensor.data_type.unit == Unit.BYTE
    value = sensor.read()
    assert np.issubdtype(np.asarray(value).dtype, np.integer)
    assert value >= 0


def test_cpu_usage_sensor_reads_percent(backend):
    cpu_ids = [s for s in backend.available_sensors() if s.startswith("CPU_USAGE_")]
    (sensor,) = backend.get_sensors({cpu_ids[0]})
    assert sensor.type == DeviceType.CPU
    assert sensor.data_type.unit == Unit.PERCENT
    value = float(sensor.read())
    assert 0.0 <= value <= 100.0


def test_get_callback_invalid_device_raises(backend):
    with pytest.raises(ValueError):
        backend._get_callback("NOT_A_REAL_DEVICE")


def test_close_is_noop(backend):
    # Should not raise.
    backend.close()


def _count_calls(monkeypatch, name, *results):
    """Replace ``psutil.<name>`` with a fake returning ``results`` in turn."""
    calls = []

    def fake(**kwargs):
        calls.append(kwargs)
        return results[len(calls) - 1]

    monkeypatch.setattr(psutil_backend.psutil, name, fake)
    return calls


def test_cpu_usage_sensors_share_one_call_per_sample(backend, monkeypatch):
    calls = _count_calls(monkeypatch, "cpu_percent", [10, 20, 30], [40, 50, 60])
    sensors = {
        s.id: s for s in backend.get_sensors({f"CPU_USAGE_{i}" for i in range(3)})
    }
    order = ["CPU_USAGE_2", "CPU_USAGE_0", "CPU_USAGE_1"]

    samples = [[float(sensors[i].read()) for i in order] for _ in range(2)]

    assert samples == [[30, 10, 20], [60, 40, 50]]
    assert calls == [{"percpu": True}] * 2


def test_single_sensor_reads_fresh_value_every_sample(backend, monkeypatch):
    _count_calls(monkeypatch, "cpu_percent", [10, 20], [30, 40], [50, 60])
    (sensor,) = backend.get_sensors({"CPU_USAGE_1"})

    assert [float(sensor.read()) for _ in range(3)] == [20, 40, 60]


def test_disk_and_net_sensors_share_one_call_per_sample(backend, monkeypatch):
    def disk(n):
        return SimpleNamespace(read_bytes=n, write_bytes=n + 1)

    def nic(n):
        return SimpleNamespace(bytes_recv=n, bytes_sent=n + 1)

    disk_calls = _count_calls(
        monkeypatch,
        "disk_io_counters",
        {"nvme_0": disk(10), "sd_a": disk(20)},
        {"nvme_0": disk(30), "sd_a": disk(40)},
    )
    net_calls = _count_calls(
        monkeypatch,
        "net_io_counters",
        {"br_lan": nic(100), "eth_0": nic(200)},
        {"br_lan": nic(300), "eth_0": nic(400)},
    )
    ids = [
        f"{prefix}_{name}"
        for prefix, names in [
            ("DISK_READ_BYTES", ["nvme_0", "sd_a"]),
            ("DISK_WRITE_BYTES", ["nvme_0", "sd_a"]),
            ("NET_READ_BYTES", ["br_lan", "eth_0"]),
            ("NET_WRITE_BYTES", ["br_lan", "eth_0"]),
        ]
        for name in names
    ]
    sensors = {s.id: s for s in backend.get_sensors(set(ids))}

    samples = [[int(sensors[i].read()) for i in ids] for _ in range(2)]

    assert samples == [
        [10, 20, 11, 21, 100, 200, 101, 201],
        [30, 40, 31, 41, 300, 400, 301, 401],
    ]
    assert disk_calls == [{"perdisk": True, "nowrap": True}] * 2
    assert net_calls == [{"pernic": True, "nowrap": True}] * 2


def test_unrequested_family_is_never_called(backend, monkeypatch):
    calls = _count_calls(monkeypatch, "cpu_freq")
    (sensor,) = backend.get_sensors({"RAM_USAGE"})

    sensor.read()
    sensor.read()

    assert calls == []
