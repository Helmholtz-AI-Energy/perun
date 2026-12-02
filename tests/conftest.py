# noqa
import configparser

import pytest
from hypothesis import settings

from perun.backend.hwmon_grace import HWMonGraceBackend
from perun.backend.nvml import NVMLBackend
from perun.backend.powercap_rapl import PowercapRAPLBackend
from perun.backend.psutil import PSUTILBackend
from perun.backend.rocmsmi import ROCMBackend
from perun.configuration import _default_config
from perun.core import Perun

settings.register_profile("no_db", database=None)
settings.load_profile("no_db")


@pytest.fixture(scope="function")
def default_config():
    default_config = configparser.ConfigParser(allow_no_value=True)
    default_config.read_dict(_default_config)
    return default_config


@pytest.fixture(scope="function")
def perun(default_config):
    perun = Perun(default_config)

    yield perun

    del perun


@pytest.fixture(scope="function")
def setup_cleanup():
    # Setup
    Perun._instances = {}
    HWMonGraceBackend._instances = {}
    NVMLBackend._instances = {}
    PowercapRAPLBackend._instances = {}
    PSUTILBackend._instances = {}
    ROCMBackend._instances = {}

    yield
    # Cleanup

    Perun._instances = {}
    HWMonGraceBackend._instances = {}
    NVMLBackend._instances = {}
    PowercapRAPLBackend._instances = {}
    PSUTILBackend._instances = {}
    ROCMBackend._instances = {}
