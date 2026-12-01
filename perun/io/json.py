"""IO Json module."""

import json

from perun.data_model.data import DataNode
from perun.io.util import NumpyEncoder


def export_json(data_node: DataNode) -> str:
    """Export DataNode to json.

    Parameters
    ----------
    data_node : DataNode
        DataNode to export.

    Returns
    -------
    str
        Json string of data node.
    """
    data_dict = data_node.to_dict(True)
    return json.dumps(data_dict, cls=NumpyEncoder)


def import_json(json_string: str) -> DataNode:
    """Create DataNode from JSON string.

    Parameters
    ----------
    json_string : str
        Json string of a data node.

    Returns
    -------
    DataNode
        Imported DataNode.
    """
    return DataNode.from_dict(json.loads(json_string))
