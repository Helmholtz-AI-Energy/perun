import configparser
import json
import subprocess
from pathlib import Path

import pytest

from perun.api.cli import _get_arg_parser, _resolve_clearable_value
from perun.core import Perun
from perun.io.text_report import sensors_table


def test_no_subcommand():
    process_out = subprocess.run(["perun"], capture_output=True, text=True, timeout=10)
    expected_result = _get_arg_parser().format_help()
    assert process_out.stdout == expected_result


@pytest.mark.parametrize(
    "flag, by_rank",
    [
        ([""], False),
        (["--all"], False),
        (["--by_rank"], True),
        (["--active"], True),
    ],
)
def test_sensors_command(flag, by_rank, perun: Perun, tmp_path: Path):
    # Run from an isolated working directory so a local ``.perun.ini`` (e.g. the
    # one shipped in the repository root) does not alter the assigned sensors.
    process_out = subprocess.run(
        ["perun", "sensors"] + flag,
        capture_output=True,
        text=True,
        timeout=10,
        cwd=tmp_path,
    ).stdout.rstrip()
    expected_result = sensors_table(
        (
            perun.g_available_sensors
            if flag[0] != "--active"
            else perun.g_assigned_sensors
        ),
        by_rank=by_rank,
    ).rstrip()
    assert process_out == expected_result


def test_showconf_command(default_config: configparser.ConfigParser, tmp_path: Path):
    # 1) Are the outputs the same?
    # Run from an isolated working directory so a local ``.perun.ini`` (e.g. the
    # one shipped in the repository root) does not override the defaults.
    processor_out = subprocess.run(
        ["perun", "showconf"], capture_output=True, text=True, cwd=tmp_path
    ).stdout
    parser = configparser.ConfigParser(allow_no_value=True)
    parser.read_string(processor_out)
    assert parser == default_config


def test_showconf_command_with_cli_args(
    default_config: configparser.ConfigParser, tmp_path: Path
):
    # 2) Are cli arguments correctly set?
    processor_out = subprocess.run(
        ["perun", "--log_lvl", "ERROR", "showconf"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    ).stdout
    parser = configparser.ConfigParser(allow_no_value=True)
    parser.read_string(processor_out)
    default_config.set("debug", "log_lvl", "ERROR")
    assert parser == default_config


def test_showconf_command_with_conf_file(
    default_config: configparser.ConfigParser, tmp_path: Path
):
    # 3) Are files read correctly?
    conf_path = tmp_path / ".perun.ini"
    default_config.set("monitor", "sampling_period", "2")
    with open(conf_path, "w+") as config_file:
        default_config.write(config_file)

    processor_out = subprocess.run(
        ["perun", "--configuration", str(conf_path), "showconf"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    ).stdout
    parser = configparser.ConfigParser(allow_no_value=True)
    parser.read_string(processor_out)
    assert parser.get("monitor", "sampling_period") == "2"
    assert parser == default_config


def test_showconf_command_with_default(
    default_config: configparser.ConfigParser, tmp_path: Path
):
    # 4) Does default ignore everything?
    conf_path = tmp_path / ".perun.ini"
    default_config.set("monitor", "sampling_period", "2")
    with open(conf_path, "w+") as config_file:
        default_config.write(config_file)

    processor_out = subprocess.run(
        ["perun", "--log_lvl", "ERROR", "--configuration", str(conf_path), "showconf"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    ).stdout
    print(processor_out)
    parser = configparser.ConfigParser(allow_no_value=True)
    parser.read_string(processor_out)
    assert default_config.get("monitor", "sampling_period") == "2"
    assert default_config.get("debug", "log_lvl") == "WARNING"
    assert parser.get("monitor", "sampling_period") == "2"
    assert parser.get("debug", "log_lvl") == "ERROR"
    assert parser != default_config

    default_config.set("monitor", "sampling_period", "0.1")
    processor_out = subprocess.run(
        [
            "perun",
            "--log_lvl",
            "ERROR",
            "--configuration",
            str(conf_path),
            "showconf",
            "--default",
        ],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    ).stdout
    print(processor_out)
    parser = configparser.ConfigParser(allow_no_value=True)
    parser.read_string(processor_out)

    assert default_config.get("monitor", "sampling_period") == "0.1"
    assert default_config.get("debug", "log_lvl") == "WARNING"
    assert parser.get("debug", "log_lvl") == "WARNING"
    assert parser.get("monitor", "sampling_period") == "0.1"
    assert parser == default_config


def test_metadata_command(perun: Perun):
    processor_out = subprocess.run(
        ["perun", "metadata"], capture_output=True, text=True, timeout=10
    ).stdout
    metadata_json = json.loads(processor_out)
    for host in perun.host_rank.keys():
        assert host in metadata_json


def test_monitor_command(tmp_path: Path):
    # Test Monitor
    test_file_path = tmp_path / "idle.py"
    with open(test_file_path, "w+") as test_file:
        test_file.write("import time\n\ntime.sleep(10)")

    results_path = tmp_path / "results"

    subprocess.run(
        f"perun monitor --data_out {results_path} {test_file_path}".split(" "),
        timeout=20,
    )

    # Expected files, hdf5 file and a text file with a date
    # Are the files in the correct folder
    result_files = list(results_path.iterdir())
    assert len(result_files) == 2
    assert results_path / "idle.hdf5" in result_files
    assert (results_path / "idle.hdf5").is_file()

    result_files.remove(results_path / "idle.hdf5")
    text_file = result_files.pop()
    assert text_file.is_file()
    assert text_file.suffix == ".txt"


def test_monitor_binary_command(tmp_path: Path):
    # Test Monitor
    results_path = tmp_path / "results"

    subprocess.run(
        f"perun monitor --data_out {results_path} --binary sleep 10".split(" "),
        timeout=20,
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


@pytest.mark.parametrize(
    "format,suffix", [("json", "json"), ("csv", "csv"), ("pickle", "pkl")]
)
def test_export_command(format: str, suffix: str, tmp_path: Path):
    test_file_path = tmp_path / "idle.py"
    with open(test_file_path, "w+") as test_file:
        test_file.write("import time\n\ntime.sleep(10)")

    results_path = tmp_path / "results"
    subprocess.run(
        f"perun monitor --data_out {results_path} {test_file_path}".split(" "),
        timeout=20,
    )

    # Expected files, hdf5 file and a text file, and a csv file
    # Are the files in the correct folder
    result_files = list(results_path.iterdir())
    assert len(result_files) == 2
    assert results_path / "idle.hdf5" in result_files

    result_files.remove(results_path / "idle.hdf5")
    text_file = result_files.pop()
    assert text_file.is_file()
    assert text_file.suffix == ".txt"

    # Test export
    subprocess.run(
        f"perun export {results_path / 'idle.hdf5'} {format}".split(" "), timeout=10
    )
    result_files = list(results_path.iterdir())
    assert len(result_files) == 3
    assert results_path / "idle.hdf5" in result_files
    assert text_file in result_files

    result_files.remove(results_path / "idle.hdf5")
    result_files.remove(text_file)

    exported_file = result_files.pop()
    assert exported_file.is_file()
    assert exported_file.suffix == f".{suffix}"


@pytest.mark.parametrize(
    "flag",
    [
        "--sampling-period",
        "--sampling_period",
    ],
)
def test_monitor_flag_dash_and_underscore_aliases(flag):
    # Both the dashed (canonical) and underscore (legacy) forms should map to
    # the same argparse destination.
    parser = _get_arg_parser()
    args = parser.parse_args(["monitor", flag, "2.0", "script.py"])
    assert args.sampling_period == 2.0


@pytest.mark.parametrize(
    "flag,dest",
    [
        ("--exclude-sensors", "exclude_sensors"),
        ("--exclude_sensors", "exclude_sensors"),
        ("--include-sensors", "include_sensors"),
        ("--exclude-backends", "exclude_backends"),
        ("--include-backends", "include_backends"),
    ],
)
def test_monitor_filter_flags(flag, dest):
    parser = _get_arg_parser()
    args = parser.parse_args(["monitor", flag, "CPU_FREQ", "script.py"])
    assert getattr(args, dest) == "CPU_FREQ"


def test_filter_options_default_to_none():
    # When not provided, the filter options default to None so that the CLI can
    # distinguish "not provided" from "provided empty".
    parser = _get_arg_parser()
    args = parser.parse_args(["monitor", "script.py"])
    assert args.exclude_sensors is None
    assert args.include_sensors is None
    assert args.exclude_backends is None
    assert args.include_backends is None


@pytest.mark.parametrize(
    "value,expected",
    [
        (None, None),
        ("", ""),
        ("   ", ""),
        ("none", ""),
        ("NONE", ""),
        ("None", ""),
        ("CPU_FREQ", "CPU_FREQ"),
    ],
)
def test_resolve_clearable_value(value, expected):
    assert _resolve_clearable_value(value) == expected


def test_monitor_clears_default_excluded_sensors(tmp_path: Path):
    # Passing an empty exclude list should clear the default excluded sensors,
    # allowing the excluded psutil sensors to be monitored again.
    test_file_path = tmp_path / "idle.py"
    test_file_path.write_text("import time\n\ntime.sleep(1)")
    results_path = tmp_path / "results"

    # Run from an isolated working directory so a local ``.perun.ini`` does not
    # interfere with the default exclude list being tested here.
    subprocess.run(
        [
            "perun",
            "monitor",
            "--data-out",
            str(results_path),
            "--exclude-sensors",
            "none",
            str(test_file_path),
        ],
        timeout=30,
        cwd=tmp_path,
    )

    result_files = list(results_path.iterdir())
    assert (results_path / "idle.hdf5") in result_files
