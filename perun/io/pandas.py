"""Pandas IO module."""

from pathlib import Path
from typing import Any

import pandas as pd

from perun.data_model.data import DataNode


def export_csv(output_path: Path, data_node: DataNode, mr_id: str) -> None:
    """Export data node to csv format.

    Parameters
    ----------
    output_path : Path
        Path to export data to.
    data_node : DataNode
        Perun data node.
    mr_id : str
        Id of Multi_run node to get data from.
    """
    columns = [
        "run id",
        "hostname",
        "device_group",
        "sensor",
        "unit",
        "magnitude",
        "timestep",
        "value",
    ]

    rows = []
    mr_node = data_node.nodes[mr_id]
    for run_n, run_node in mr_node.nodes.items():
        rows.extend(_rows_from_run_node(run_node, run_n))

    df = pd.DataFrame(rows, columns=columns)
    df.to_csv(output_path)


def _rows_from_run_node(run_node: DataNode, run_n: int) -> list[tuple[Any, ...]]:
    """Create table rows from a RUN type data node.

    Parameters
    ----------
    run_node : DataNode
        RUN type node
    run_n : int
        Id number of data node

    Returns
    -------
    list[tuple[Any, ...]]
        List of tuples with table entries.
    """
    rows: list[tuple[Any, ...]] = []
    for host_id, host_node in run_node.nodes.items():
        for device_group_id, device_group_node in host_node.nodes.items():
            for sensor_id, sensor_node in device_group_node.nodes.items():
                if sensor_node.raw_data is not None:
                    raw_data = sensor_node.raw_data
                    unit = raw_data.v_md.unit.value
                    mag = raw_data.v_md.mag.value
                    for i in range(len(raw_data.timesteps)):
                        rows.append(
                            (
                                run_n,
                                host_id,
                                device_group_id,
                                sensor_id,
                                unit,
                                mag,
                                raw_data.timesteps[i],
                                raw_data.values[i],
                            )
                        )

    return rows
