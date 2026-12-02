import os
import subprocess
import time
from pathlib import Path

import perun


def test_perun_decorator_cli(tmp_path: Path):
    # Test case for perun decorator
    # Add your test logic here

    test_file_path = Path("./tests/scripts/sleep_decorated.py")
    results_path = tmp_path / "results/"
    results_path.mkdir()

    subprocess.run(
        f"python {test_file_path}".split(" "),
        timeout=20,
        env={**os.environ, "PERUN_DATA_OUT": str(results_path)},
    )

    # Expected files, hdf5 file and a text file with a date
    # Are the files in the correct folder
    result_files = list(results_path.iterdir())
    assert len(result_files) == 2
    assert results_path / "sleep.hdf5" in result_files
    assert (results_path / "sleep.hdf5").is_file()

    result_files.remove(results_path / "sleep.hdf5")
    text_file = result_files.pop()
    assert text_file.is_file()
    assert text_file.suffix == ".txt"


def test_perun_decorator(tmp_path: Path, setup_cleanup: None):
    results_path = tmp_path / "results"

    @perun.perun(data_out=str(results_path))
    def perun_sleep(secs: int):
        time.sleep(secs)

    # Run function
    perun_sleep(10)

    # Expected files, hdf5 file and a text file with a date
    # Are the files in the correct folder
    result_files = list(results_path.iterdir())
    assert len(result_files) == 2
    assert results_path / "perun_sleep.hdf5" in result_files
    assert (results_path / "perun_sleep.hdf5").is_file()

    result_files.remove(results_path / "perun_sleep.hdf5")
    text_file = result_files.pop()
    assert text_file.is_file()
    assert text_file.suffix == ".txt"


def test_monitor_decorator(tmp_path: Path, setup_cleanup: None):
    results_path = tmp_path / "results"

    @perun.monitor()
    def monitor_sleep(secs: int):
        time.sleep(secs)

    @perun.perun(data_out=str(results_path))
    def perun_sleep(secs: int):
        monitor_sleep(secs)

    # Run function
    perun_sleep(10)

    # Expected files, hdf5 file and a text file with a date
    # Are the files in the correct folder
    result_files = list(results_path.iterdir())
    assert len(result_files) == 2
    assert results_path / "perun_sleep.hdf5" in result_files
    assert (results_path / "perun_sleep.hdf5").is_file()

    result_files.remove(results_path / "perun_sleep.hdf5")
    text_file = result_files.pop()
    assert text_file.is_file()
    assert text_file.suffix == ".txt"
