"""IO Module."""

import enum
import logging
from datetime import datetime
from pathlib import Path
from typing import Self

from perun.data_model.data import DataNode
from perun.io.bench import export_bench
from perun.io.hdf5 import export_hdf5, import_hdf5
from perun.io.json import export_json, import_json
from perun.io.pandas import export_csv
from perun.io.pickle import export_pickle, import_pickle
from perun.io.text_report import text_report

log = logging.getLogger(__name__)

_suffixes = {
    "text": "txt",
    "json": "json",
    "hdf5": "hdf5",
    "pickle": "pkl",
    "csv": "csv",
    "bench": "json",
}


class IOFormat(enum.Enum):
    """Available IO file formats."""

    TEXT = "text"
    JSON = "json"
    HDF5 = "hdf5"
    PICKLE = "pickle"
    CSV = "csv"
    BENCH = "bench"

    @property
    def suffix(self) -> str:
        """Return file suffix from format.

        Returns
        -------
        str
            File suffix.
        """
        return _suffixes[self.value]

    @classmethod
    def from_suffix(cls, suffix: str) -> Self:
        """Return format from suffix.

        The suffix is matched exactly (ignoring a leading dot and case) against
        the known format suffixes. Substring matching is intentionally avoided
        because several suffixes share characters (e.g. ``json`` vs ``bench``'s
        ``json``), which previously led to the wrong format being selected
        depending on dictionary ordering.

        Parameters
        ----------
        suffix : str
            File suffix, with or without a leading dot.

        Returns
        -------
        IOFormat
            Matching format.
        """
        normalized = suffix.lower().lstrip(".")
        for key, value in _suffixes.items():
            if value == normalized:
                return cls(key)
        raise ValueError(f"Invalid file format for suffix '{suffix}'.")


def export_to(
    output_path: Path, data_node: DataNode, format: IOFormat, mr_id: str = ""
) -> None:
    """Export DataNode structure to the selected format.

    Parameters
    ----------
    output_path : Path
        Output Path.
    data_node : DataNode
        DataNode Object.
    format : IOFormat
        Selected output format.
    mr_id : str | None, optional
        Run id to extract from DataNode, by default None.

    Raises
    ------
    Exception
        If the data has not been processed.
    """
    if not data_node.processed:
        log.error("Data has not been processed before import. Proceed with caution.")
        raise Exception("DataNode needs to be processed before it can be exported.")

    if not output_path.exists():
        log.warning("Output directory does not exist. Creating it.")
        output_path.mkdir(parents=True)

    if mr_id == "" and (
        format == IOFormat.BENCH or format == IOFormat.TEXT or format == IOFormat.CSV
    ):
        log.info("No run ID provided, using last executed run to generate output")
        last_dt = datetime.min
        for node in data_node.nodes.values():
            exec_dt = datetime.fromisoformat(node.metadata["execution_dt"])
            if exec_dt > last_dt:
                last_dt = exec_dt
                mr_id = node.id

    report_str: str | bytes
    if format == IOFormat.JSON:
        file_type = "w"
        output_path = output_path / f"{data_node.id}.{format.suffix}"

        if output_path.exists() and output_path.is_file():
            log.info(f"Overwriting existing file {output_path}")

        report_str = export_json(data_node)
        with open(output_path, file_type) as file:
            file.write(report_str)

    elif format == IOFormat.HDF5:
        output_path = output_path / f"{data_node.id}.{format.suffix}"
        if output_path.exists() and output_path.is_file():
            log.info(f"Overwriting existing file {output_path}")

        export_hdf5(output_path, data_node)

    elif format == IOFormat.PICKLE:
        file_type = "wb"

        output_path = output_path / f"{data_node.id}.{format.suffix}"

        if output_path.exists() and output_path.is_file():
            log.info(f"Overwriting existing file {output_path}")

        report_str = export_pickle(data_node)
        with open(output_path, file_type) as file:
            file.write(report_str)

    elif format == IOFormat.CSV:
        output_path = output_path / f"{data_node.id}_{mr_id}.{format.suffix}"

        if output_path.exists() and output_path.is_file():
            log.info(f"Overwriting existing file {output_path}")

        export_csv(output_path, data_node, mr_id)
    elif format == IOFormat.BENCH:
        file_type = "w"
        output_path = output_path / f"{data_node.id}_{mr_id}.{format.suffix}"

        if output_path.exists() and output_path.is_file():
            log.info(f"Overwriting existing file {output_path}")

        report_str = export_bench(data_node, mr_id)
        with open(output_path, file_type) as file:
            file.write(report_str)

    elif format == IOFormat.TEXT:
        file_type = "w"
        output_path = output_path / f"{data_node.id}_{mr_id}.{format.suffix}"

        if output_path.exists() and output_path.is_file():
            log.info(f"Overwriting existing file {output_path}")

        report_str = text_report(data_node, mr_id)
        with open(output_path, file_type, encoding="utf-8") as file:
            file.write(report_str)


def import_from(file_path: Path, format: IOFormat) -> DataNode:
    """Import DataNode structure from path. If no format is given, it is inferred from the file suffix.

    Parameters
    ----------
    file_path : Path
        Path to file.
    format : IOFormat
        File format.

    Returns
    -------
    DataNode
        Perun DataNode structure.
    """
    if format == IOFormat.JSON:
        with open(file_path) as file:
            data_node = import_json(file.read())
    elif format == IOFormat.HDF5:
        data_node = import_hdf5(file_path)
    elif format == IOFormat.PICKLE:
        with open(file_path, "rb") as file:
            data_node = import_pickle(file.read())
    else:
        raise ValueError("File format is not supported.")

    return data_node
