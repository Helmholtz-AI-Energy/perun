"""Monitor module."""

import enum
import logging
import multiprocessing
import time
from collections.abc import Callable
from configparser import ConfigParser
from multiprocessing import Event, Process, Queue
from multiprocessing.synchronize import Event as EventClass
from queue import Empty
from subprocess import Popen
from typing import Any

import numpy as np

from perun.backend.backend import Backend
from perun.comm import Comm
from perun.data_model.data import DataNode, LocalRegions, NodeType
from perun.data_model.measurement_type import Number
from perun.monitoring.subprocess import (
    _warn_on_slow_read,
    create_node,
    perun_subprocess,
    prep_sensors,
)
from perun.processing import (
    AggregateType,
    Magnitude,
    Metric,
    MetricMetaData,
    MetricType,
    Stats,
    Unit,
    process_data_node,
)

from .application import Application

log = logging.getLogger(__name__)


class MonitorStatus(enum.Enum):
    """
    Represents the status of a monitor.

    Attributes
    ----------
    SETUP: The monitor is being set up.
    RUNNING: The monitor is running.
    PROCESSING: The monitor is processing data.
    SCRIPT_ERROR: An error occurred in the monitor's script.
    PERUN_ERROR: An error occurred in the Perun system.
    MPI_ERROR: An error occurred in the MPI system.
    FILE_NOT_FOUND: The required file was not found.
    """

    SETUP = enum.auto()
    READY = enum.auto()
    RUNNING = enum.auto()
    PROCESSING = enum.auto()
    SCRIPT_ERROR = enum.auto()
    PERUN_ERROR = enum.auto()
    SP_ERROR = enum.auto()
    MPI_ERROR = enum.auto()
    FILE_NOT_FOUND = enum.auto()
    CLOSED = enum.auto()


PERUN_MP_START_METHOD: str = "spawn"


class PerunMonitor:
    """
    The PerunMonitor class is responsible for monitoring the application and collecting data.

    Parameters
    ----------
    app : Application
        The application to be monitored.
    comm : Comm
        The communication object for inter-process communication.
    backends : dict[str, Backend]
        The backends for data collection.
    l_assigned_sensors : dict[str, tuple]
        The sensors assigned to the local rank.
    live_callback_inits : dict[str, Callable[[], Callable[[dict[str, Number]], None]]]
        Live callback initializers, by callback name.
    config : ConfigParser
        The configuration parser object.

    Attributes
    ----------
    _app : Application
        The application to be monitored.
    _comm : Comm
        The communication object for inter-process communication.
    _l_sensors_config : dict[str, tuple]
        The configuration for local sensors.
    _backends : dict[str, Backend]
        The backends for data collection.
    _config : ConfigParser
        The configuration parser object.
    status : MonitorStatus
        The current status of the monitor.
    """

    def __init__(
        self,
        app: Application,
        comm: Comm,
        backends: dict[str, Backend],
        l_assigned_sensors: dict[str, tuple],
        live_callback_inits: dict[
            str, Callable[[], Callable[[dict[str, Number]], None]]
        ],
        config: ConfigParser,
    ) -> None:
        self._app = app
        self._comm = comm
        self._backends = backends
        self._l_assigned_sensors = l_assigned_sensors
        self._live_callback_inits = live_callback_inits
        self._config = config

        self.status = MonitorStatus.SETUP

        self.sp_ready_event: EventClass = Event()
        self.start_event: EventClass = Event()
        self.stop_event: EventClass = Event()
        self.close_event: EventClass = Event()
        self.queue: Queue | None = None
        self.perunSP: Process | None = None

    def close(self) -> None:
        """Close the monitor."""
        self._close_subprocess()
        self.status = MonitorStatus.CLOSED

    def _create_subprocess(self) -> None:
        self.queue = Queue()
        self.perunSP = Process(
            target=perun_subprocess,
            args=[
                self.queue,
                self._comm.get_rank(),
                self._l_assigned_sensors,
                self._config,
                self.sp_ready_event,
                self.start_event,
                self.stop_event,
                self.close_event,
                self._config.getfloat("monitor", "sampling_period"),
                self._live_callback_inits,
            ],
        )
        log.info(f"Rank {self._comm.get_rank()}: Starting monitoring subprocess")
        self.perunSP.start()
        log.info(f"Rank {self._comm.get_rank()}: Started monitoring subprocess")
        log.debug(f"Rank {self._comm.get_rank()}: Alive: {self.perunSP.is_alive()}")
        log.debug(f"Rank {self._comm.get_rank()}: SP PID: {self.perunSP.pid}")
        log.debug(
            f"Rank {self._comm.get_rank()}: SP Exit Code: {self.perunSP.exitcode}"
        )
        log.info(f"Rank {self._comm.get_rank()}: Monitoring subprocess started")

    def _check_subprocess_health(self) -> None:
        event_set = self.sp_ready_event.wait(30)
        if self.perunSP and not event_set:
            log.error(
                f"Rank {self._comm.get_rank()}: Children: {multiprocessing.active_children()}"
            )
            log.error(
                f"Rank {self._comm.get_rank()}: Monitoring subprocess did not start in time"
            )
            log.error(f"Rank {self._comm.get_rank()}: Alive: {self.perunSP.is_alive()}")
            log.error(f"Rank {self._comm.get_rank()}: SP PID: {self.perunSP.pid}")
            log.error(f"Rank {self._comm.get_rank()}: SP Exit Code: {self.perunSP}")
            self.status = MonitorStatus.SP_ERROR
            self._close_subprocess()

        log.info(f"Rank {self._comm.get_rank()}: Waiting for everyones status")
        self.all_status = self._comm.allgather(self.status)
        if MonitorStatus.SP_ERROR in self.all_status:
            log.error(f"Rank {self._comm.get_rank()}: Stopping run")
            log.error(
                f"Rank {self._comm.get_rank()}: Children: {multiprocessing.active_children()}"
            )

            self.status = MonitorStatus.SP_ERROR
        self.status = MonitorStatus.READY

    def run_application(
        self,
        run_id: str,
        record: bool = True,
    ) -> tuple[MonitorStatus, DataNode | None, Any]:
        """
        Run the application and returns the monitor status and data node.

        Parameters
        ----------
        run_id : str
            The ID of the run.
        record : bool, optional
            Whether to record data or not. Defaults to True.

        Returns
        -------
        tuple[MonitorStatus, DataNode | None, Any]
            A tuple containing the monitor status and the data node, and the application result.

        Raises
        ------
        SystemExit
            If the application exits using exit(), quit(), or sys.exit().
        Exception
            If an error occurs in the monitored script.

        Notes
        -----
        - If `record` is True, the method performs the following steps:
            1. Gets the sensor configuration.
            2. If there are assigned devices, creates a subprocess to run the application.
            3. Starts the application and waits for it to be ready.
            4. Runs the application.
            5. Stops the application and retrieves the data.
        - If `record` is False, the method simply runs the application without recording data.
        """
        log.info(f"Rank {self._comm.get_rank()}: _run_application")

        if record:
            if self._app.is_binary:
                return self._run_binary_app(run_id)
            else:
                self._comm.barrier()
                return self._run_python_app(run_id)
        else:
            result = None
            try:
                result = self._app.run()
            except SystemExit:
                self.status = MonitorStatus.SCRIPT_ERROR
                log.warning(
                    "The application exited using exit(), quit() or sys.exit(). This is not the recommended way to exit an application, as it complicates the data collection process. Please refactor your code."
                )
            except Exception as e:
                self.status = MonitorStatus.SCRIPT_ERROR
                log.error(
                    f"Rank {self._comm.get_rank()}:  Found error on monitored application: {str(self._app)}"
                )
                s, r = getattr(e, "message", str(e)), getattr(e, "message", repr(e))
                log.error(f"Rank {self._comm.get_rank()}: {s}")
                log.error(f"Rank {self._comm.get_rank()}: {r}")
            return self.status, None, result

    def _run_python_app(
        self, run_id: str
    ) -> tuple[MonitorStatus, DataNode | None, Any]:
        # 3) Start application
        log.info(f"Rank {self._comm.get_rank()}: Starting App")

        if (
            len(self._l_assigned_sensors.keys()) > 0
            and self.status != MonitorStatus.READY
        ):
            self._create_subprocess()
        else:
            self.sp_ready_event.set()  #

        self._check_subprocess_health()

        if self.status != MonitorStatus.READY:
            raise SystemError("Not ready for monitoring, exiting!")

        self.local_regions = LocalRegions()
        self.status = MonitorStatus.RUNNING
        self.start_event.set()
        starttime_ns = time.perf_counter_ns()
        self.local_regions.start_time_ns = starttime_ns
        try:
            log.info(f"Rank {self._comm.get_rank()}: Running app {self._app}")
            app_result = self._app.run()
            endtime_ns = time.perf_counter_ns()
        except SystemExit:
            self.status = MonitorStatus.SCRIPT_ERROR
            log.info(
                "The application exited using exit(), quit() or sys.exit(). This is not the recommended way to exit an application, as it complicates the data collection process. Please refactor your code."
            )
            recovered_nodes = self._handle_failed_run(
                starttime_ns, time.perf_counter_ns()
            )
            return self.status, recovered_nodes, None

        except Exception as e:
            self.status = MonitorStatus.SCRIPT_ERROR
            log.error(
                f"Rank {self._comm.get_rank()}:  Found error on monitored script: {str(self._app)}"
            )
            s, r = getattr(e, "message", str(e)), getattr(e, "message", repr(e))
            log.error(f"Rank {self._comm.get_rank()}: {s}")
            log.error(f"Rank {self._comm.get_rank()}: {r}")
            self.stop_event.set()
            log.error(
                f"Rank {self._comm.get_rank()}:  Set start and stop event forcefully"
            )
            recovered_nodes = self._handle_failed_run(
                starttime_ns, time.perf_counter_ns()
            )
            return self.status, recovered_nodes, None

        self.stop_event.set()
        self.status = MonitorStatus.PROCESSING
        # run_stoptime = datetime.utcnow()
        log.info(f"Rank {self._comm.get_rank()}: App Stopped")
        node = self._process_single_run(run_id, starttime_ns, endtime_ns)

        # 4) App finished, stop subrocess and get data
        self.status = MonitorStatus.READY
        return self.status, node, app_result

    def _run_binary_app(
        self, run_id: str
    ) -> tuple[MonitorStatus, DataNode | None, Any]:
        # 1) Prepare sensors
        (
            t_metadata,
            l_sensors,
        ) = prep_sensors(self._backends, self._l_assigned_sensors)
        log.debug(f"SP: backends -- {self._backends}")
        log.debug(f"SP: l_sensor_config -- {self._l_assigned_sensors}")
        log.debug(f"Rank {self._comm.get_rank()}: perunSP lSensors: {l_sensors}")

        timesteps: list[int] = []
        raw_values: list[list[Number]] = []
        for _ in l_sensors:
            raw_values.append([])

        sampling_period = self._config.getfloat("monitor", "sampling_period")

        # 2) Start monitoring process
        starttime_ns = time.perf_counter_ns()
        process = Popen([self._app.name, *self._app.args])

        warned = False

        timesteps.append(starttime_ns)
        for idx, device in enumerate(l_sensors):
            raw_values[idx].append(device.read())

        exit_code = process.poll()
        delta = (time.perf_counter_ns() - timesteps[-1]) * 1e-9
        warned = _warn_on_slow_read(delta, sampling_period, warned)

        while not isinstance(exit_code, int):
            time.sleep(max(sampling_period - delta, 0.0))
            timesteps.append(time.perf_counter_ns())
            for idx, device in enumerate(l_sensors):
                raw_values[idx].append(device.read())

            exit_code = process.poll()
            delta = (time.perf_counter_ns() - timesteps[-1]) * 1e-9
            warned = _warn_on_slow_read(delta, sampling_period, warned)

        endtime_ns = time.perf_counter_ns()
        timesteps.append(time.perf_counter_ns())
        for idx, device in enumerate(l_sensors):
            raw_values[idx].append(device.read())
        log.info(
            f"Rank {self._comm.get_rank()}: App Stopped with exit code {exit_code}"
        )

        # 3) Create data node
        host_node = create_node(
            timesteps, t_metadata, raw_values, l_sensors, self._config
        )
        process_data_node(host_node, self._config)
        global_regions = [LocalRegions(starttime_ns)]

        if len(l_sensors) == 0:
            metrics = {
                MetricType.RUNTIME: Metric(
                    type=MetricType.RUNTIME,
                    value=np.float32((endtime_ns - starttime_ns) / 1e9),
                    metric_md=MetricMetaData(
                        Unit.SECOND,
                        Magnitude.ONE,
                        np.dtype("float32"),
                        np.float32(0),
                        np.finfo("float32").max,
                        np.float32(-1),
                    ),
                    agg=AggregateType.MAX,
                )
            }
            host_node.metrics.update(metrics)

        # 4) Collect data from everyone on the first rank
        run_node = DataNode(
            id=run_id, type=NodeType.RUN, nodes={host_node.id: host_node}
        )
        run_node.add_region_data(global_regions, starttime_ns)

        return MonitorStatus.READY, run_node, None

    def _handle_failed_run(self, starttime_ns: int, endtime_ns: int) -> DataNode | None:
        available_ranks = self._comm.check_available_ranks()

        log.error(f"Rank {self._comm.get_rank()}: Available ranks {available_ranks}")
        try:
            recoverd_nodes = self._process_single_run(
                "failed",
                starttime_ns,
                endtime_ns,
                available_ranks=available_ranks,
                queue_timeout=self._config.getint("monitor", "queue_timeout"),
            )
        except Empty:
            log.error(
                "Non of the available ranks have any monitoring data. Closing without generating a report."
            )
            self._close_subprocess()
            return None

        except ValueError:
            log.error(
                "Non of the available ranks have any monitoring data. Closing without generating a report."
            )
            self._close_subprocess()
            return None
        else:
            if recoverd_nodes:
                # Mark run as failed in the configuration
                app_name = "failed_" + self._config.get("output", "app_name")
                self._config.set("output", "app_name", app_name)
                # self.config.set("output", "run_id", "failed_" + self.config.get("output", "run_id"))
                self._close_subprocess()
                return recoverd_nodes
        self._close_subprocess()
        return None

    def _process_single_run(
        self,
        run_id: str,
        starttime_ns: int,
        endtime_ns: int,
        available_ranks: list[int] | None = None,
        queue_timeout: int = 60,
    ) -> DataNode | None:
        """Collect data from subprocess and pack it in a data node.

        Parameters
        ----------
        run_id : str
            The id to use for the data node.
        starttime_ns : int
            Start time of the run.
        endtime_ns : int
            End time of the run.
        available_ranks: list[int], optional
            List of available rank. Only relevant if some ranks failed mid run.
        queue_timeout: int, optional
            Seconds to wait for a result from the monitoring subprocess before considering it failed. Change this in the configuration for particularlly long and large runs. Defaults to 60 seconds.

        Returns
        -------
        DataNode or None
            If the rank spawned a subprocess, returns the data node with the data, else
        """
        if self.queue and self.perunSP:
            log.info(f"Rank {self._comm.get_rank()}: Collecting queue data.")
            node_data = self.queue.get(block=True, timeout=queue_timeout)
        else:
            node_data = None

        log.info(f"Rank {self._comm.get_rank()}: Gathering data.")

        # 5) Collect data from everyone on the first rank
        data_nodes: list[DataNode] | None = None
        global_regions: list[LocalRegions] | None = None
        if not available_ranks:
            data_nodes = self._comm.gather(node_data, root=0)
            global_regions = self._comm.gather(self.local_regions, root=0)
        else:
            data_nodes = self._comm.gather_from_ranks(
                node_data, ranks=available_ranks, root=available_ranks[0]
            )
            global_regions = self._comm.gather_from_ranks(
                self.local_regions, ranks=available_ranks, root=available_ranks[0]
            )
        metrics: dict[MetricType, Metric | Stats] = {}
        if data_nodes and global_regions:
            data_nodes_dict = {node.id: node for node in data_nodes if node}
            if len(data_nodes_dict) == 0:
                log.warning(f"Rank {self._comm.get_rank()}: No rank reported any data.")
                metrics[MetricType.RUNTIME] = Metric(
                    type=MetricType.RUNTIME,
                    value=np.float32((endtime_ns - starttime_ns) / 1e9),
                    metric_md=MetricMetaData(
                        Unit.SECOND,
                        Magnitude.ONE,
                        np.dtype("float32"),
                        np.float32(0),
                        np.finfo("float32").max,
                        np.float32(-1),
                    ),
                    agg=AggregateType.MAX,
                )

            # 6) On the first rank, create run node
            run_node = DataNode(
                id=run_id, type=NodeType.RUN, nodes=data_nodes_dict, metrics=metrics
            )
            run_node.add_region_data(global_regions, starttime_ns)

            return run_node
        return None

    def _close_subprocess(self) -> None:
        """Close the subprocess."""
        self.close_event.set()
        if self.perunSP and self.queue:
            self.perunSP.join(10)
            log.debug(f"SP exit code {self.perunSP.exitcode}")
            if self.perunSP.exitcode is None:
                log.warning(
                    f"Rank {self._comm.get_rank()}: Monitoring subprocess did not close in time, terminating."
                )
                self.perunSP.terminate()
                self.perunSP.join()
                if self.perunSP.exitcode and self.perunSP.exitcode != 0:  # ty: ignore[redundant-condition]
                    log.warning(
                        f"Rank {self._comm.get_rank()}: Monitoring subprocess exited with code {self.perunSP.exitcode}"
                    )

            self.queue.close()
            self.queue = None
            log.info(f"Rank {self._comm.get_rank()}: Monitoring subprocess closed")
