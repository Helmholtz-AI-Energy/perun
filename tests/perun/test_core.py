from pathlib import Path

from perun.core import Perun
from perun.io.io import IOFormat, import_from
from perun.monitoring.application import Application


def test_binary_app(tmp_path: Path, perun: Perun):
    result_path = tmp_path / "results"

    app = Application("sleep", perun.config, is_binary=True, args=("10",))
    assert app.name == "sleep"
    assert app.args == ("10",)
    assert app.kwargs == {}
    assert app.is_binary

    if perun.comm.get_size() == 1:
        perun.config.set("output", "data_out", str(result_path))

        perun.monitor_application(app)

        result_files = list(result_path.iterdir())
        assert len(result_files) == 2
        assert result_path / "sleep.hdf5" in result_files
        assert (result_path / "sleep.hdf5").is_file()

        result_files.remove(result_path / "sleep.hdf5")
        text_file = result_files.pop()
        assert text_file.is_file()
        assert text_file.suffix == ".txt"


def test_multirun_id_set_correctly(tmp_path: Path, perun: Perun):
    result_path = tmp_path / "results"
    perun.config.set("output", "data_out", str(result_path))
    perun.config.set("output", "run_id", "test_multirun_id")

    app = Application("sleep", perun.config, is_binary=True, args=("1",))
    perun.monitor_application(app)

    result_files = list(result_path.iterdir())
    assert result_path / "sleep.hdf5" in result_files
    assert result_path / "sleep_test_multirun_id.txt" in result_files

    # Verify that the multi-run ID was set correctly

    data_node = import_from(result_path / "sleep.hdf5", IOFormat.HDF5)
    assert data_node.id == "sleep"
    assert "test_multirun_id" in data_node.nodes.keys()


def test_script_error(tmp_path: Path, perun: Perun):
    result_path = tmp_path / "results"
    perun.config.set("output", "data_out", str(result_path))
    perun.config.set("output", "app_name", "error")
    perun.config.set("output", "run_id", "attempt")

    app = Application("./tests/scripts/error.py", perun.config)
    perun.monitor_application(app)

    result_files = list(result_path.iterdir())
    assert result_path / "failed_error.hdf5" in result_files
    assert len(result_files) == 2


def test_script_exit(tmp_path: Path, perun: Perun):
    result_path = tmp_path / "results"
    perun.config.set("output", "data_out", str(result_path))
    perun.config.set("output", "app_name", "exit")
    perun.config.set("output", "run_id", "dont")

    app = Application("./tests/scripts/exit.py", perun.config)
    perun.monitor_application(app)
