import pytest

from perun.io.io import IOFormat


@pytest.mark.parametrize(
    "suffix, expected",
    [
        ("txt", IOFormat.TEXT),
        (".txt", IOFormat.TEXT),
        ("HDF5", IOFormat.HDF5),
        (".hdf5", IOFormat.HDF5),
        ("pkl", IOFormat.PICKLE),
        ("csv", IOFormat.CSV),
        # "json" is shared by JSON and BENCH; the first registered match wins.
        ("json", IOFormat.JSON),
    ],
)
def test_from_suffix_valid(suffix, expected):
    assert IOFormat.from_suffix(suffix) == expected


def test_from_suffix_invalid():
    with pytest.raises(ValueError):
        IOFormat.from_suffix("not_a_format")


def test_from_suffix_is_exact_not_substring():
    """A suffix like ``txt`` must not accidentally match unrelated formats."""
    # "t" is a substring of several suffixes; ensure it does not resolve.
    with pytest.raises(ValueError):
        IOFormat.from_suffix("t")


def test_suffix_roundtrip():
    for fmt in IOFormat:
        assert IOFormat(fmt.value).suffix == fmt.suffix


def _app_with_regions():
    import configparser

    import numpy as np

    from perun.configuration import _default_config
    from perun.data_model.data import DataNode, LocalRegions, NodeType
    from perun.data_model.measurement_type import Magnitude, MetricMetaData, Unit
    from perun.data_model.sensor import DeviceType, Sensor
    from perun.monitoring.subprocess import create_node, prep_sensors
    from perun.processing import process_data_node

    config = configparser.ConfigParser(allow_no_value=True)
    config.read_dict(_default_config)

    rapl_md = MetricMetaData(
        Unit.JOULE,
        Magnitude.MICRO,
        np.dtype("uint64"),
        np.uint64(0),
        np.uint64(262143328850),
        np.uint64(262143328850),
    )
    ram_md = MetricMetaData(
        Unit.BYTE,
        Magnitude.ONE,
        np.dtype("uint64"),
        np.uint64(0),
        np.uint64(2**40),
        np.uint64(0),
    )
    sensors = [
        Sensor("CPU_0_package-0", DeviceType.CPU, {}, rapl_md, lambda: 0),
        Sensor("RAM_USAGE", DeviceType.RAM, {}, ram_md, lambda: 0),
    ]
    t_md, _ = prep_sensors({}, {})
    start_ns = 10**12
    # 50 W for 1 s, sampled every 100 ms.
    timesteps = [start_ns + i * 100_000_000 for i in range(11)]
    energy_uj = [np.uint64(1000 + i * 5_000_000) for i in range(11)]
    ram = [np.uint64(16_000_000_123 + i) for i in range(11)]

    runs = {}
    for run_id in ("0", "1"):
        host = create_node(timesteps, t_md, [energy_uj, ram], sensors, config)
        host.id = "host-a"
        process_data_node(host, config)
        host.metadata["mpi_ranks"] = [0]
        run = DataNode(id=run_id, type=NodeType.RUN, nodes={"host-a": host})
        regions = LocalRegions(start_time_ns=start_ns)
        regions.hostname = "host-a"
        regions._regions = {
            "train_step": [start_ns + 200_000_000, start_ns + 500_000_000]
        }
        run.add_region_data([regions], start_ns)
        runs[run_id] = process_data_node(run, config)

    mr = DataNode(
        "2026-12-14T00:00:00",
        NodeType.MULTI_RUN,
        metadata={
            "execution_dt": "2026-12-14T00:00:00",
            "post-processing.price_unit": "EUR",
        },
        nodes=runs,
    )
    process_data_node(mr, config)
    app = DataNode(
        "app",
        NodeType.APP,
        metadata={"creation_dt": "a", "last_execution_dt": "b"},
        nodes={mr.id: mr},
    )
    return process_data_node(app, config)


def test_json_export_import_roundtrip(tmp_path):
    import numpy as np

    from perun.data_model.data import MetricType
    from perun.io.io import export_to, import_from
    from perun.io.text_report import text_report

    app = _app_with_regions()
    export_to(tmp_path, app, IOFormat.JSON)
    imported = import_from(tmp_path / "app.json", IOFormat.JSON)

    assert imported.metrics[MetricType.ENERGY].sum == pytest.approx(
        app.metrics[MetricType.ENERGY].sum
    )
    mr_id = next(iter(app.nodes))
    for run_id, run in app.nodes[mr_id].nodes.items():
        imported_run = imported.nodes[mr_id].nodes[run_id]
        assert imported_run.metrics[MetricType.ENERGY].value == pytest.approx(
            run.metrics[MetricType.ENERGY].value
        )
        region = run.regions["train_step"]
        imported_region = imported_run.regions["train_step"]
        assert imported_region.processed
        assert imported_region.runs_per_rank.mean == region.runs_per_rank.mean
        np.testing.assert_allclose(imported_region.raw_data[0], region.raw_data[0])
        assert imported_region.metrics[MetricType.POWER].mean == pytest.approx(
            region.metrics[MetricType.POWER].mean
        )

        sensors = run.nodes["host-a"].nodes
        imported_sensors = imported_run.nodes["host-a"].nodes
        for group_id, group in sensors.items():
            assert imported_sensors[group_id].device_type == group.device_type
            for sensor_id, sensor in group.nodes.items():
                imported_raw = imported_sensors[group_id].nodes[sensor_id].raw_data
                assert imported_raw.values.dtype == sensor.raw_data.v_md.dtype
                np.testing.assert_array_equal(
                    imported_raw.values, sensor.raw_data.values
                )

    # The imported data can be used for reports and other exports.
    assert "train_step" in text_report(imported, mr_id)
    export_to(tmp_path / "out", imported, IOFormat.HDF5)


def test_json_import_reads_files_written_by_older_versions():
    import json

    from perun.data_model.data import MetricType
    from perun.io.json import export_json, import_json

    app = _app_with_regions()

    def wrap_nodes(node_dict):
        # Older versions serialized the children as a one element list.
        for child in node_dict["nodes"].values():
            wrap_nodes(child)
        node_dict["nodes"] = [node_dict["nodes"]]

    old_style = json.loads(export_json(app))
    wrap_nodes(old_style)
    imported = import_json(json.dumps(old_style))
    assert imported.metrics[MetricType.ENERGY].sum == pytest.approx(
        app.metrics[MetricType.ENERGY].sum
    )


def test_json_import_reads_float32_timesteps_written_by_older_versions(tmp_path):
    import json

    import numpy as np

    from perun.data_model.data import MetricType
    from perun.io.io import export_to, import_from
    from perun.io.json import export_json, import_json
    from perun.io.text_report import text_report

    app = _app_with_regions()

    def downcast_timesteps(node_dict):
        # Older versions stored sensor timesteps as float32.
        for child in node_dict["nodes"].values():
            downcast_timesteps(child)
        if node_dict.get("raw_data"):
            node_dict["raw_data"]["t_md"].update(
                dtype="float32", max=float(np.finfo("float32").max)
            )

    old_style = json.loads(export_json(app))
    downcast_timesteps(old_style)
    imported = import_json(json.dumps(old_style))

    mr_id = next(iter(app.nodes))
    sensor = imported.nodes[mr_id].nodes["0"].nodes["host-a"].nodes["cpu"]
    raw_data = sensor.nodes["CPU_0_package-0"].raw_data
    assert raw_data.timesteps.dtype == np.float32
    assert "train_step" in text_report(imported, mr_id)

    export_to(tmp_path, imported, IOFormat.HDF5)
    reimported = import_from(tmp_path / "app.hdf5", IOFormat.HDF5)
    sensor = reimported.nodes[mr_id].nodes["0"].nodes["host-a"].nodes["cpu"]
    assert sensor.nodes["CPU_0_package-0"].raw_data.timesteps.dtype == np.float32
    assert reimported.metrics[MetricType.ENERGY].sum == pytest.approx(
        app.metrics[MetricType.ENERGY].sum
    )
