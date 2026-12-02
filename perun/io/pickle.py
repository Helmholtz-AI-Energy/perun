"""IO Pickle module."""

import pickle

from perun.data_model.data import DataNode


def export_pickle(data_node: DataNode) -> bytes:
    """Export data node to pickle file.

    Parameters
    ----------
    data_node : DataNode
        Data Node.

    Returns
    -------
    bytes
        Binary data to write to file.
    """
    return pickle.dumps(data_node)


def import_pickle(pickle_data: bytes) -> DataNode:
    """Import DataNode from pickled data file.

    Parameters
    ----------
    pickle_data : bytes
        Binary Data.

    Returns
    -------
    DataNode
        DataNode.
    """
    obj = pickle.loads(pickle_data)
    if isinstance(obj, DataNode):
        return obj
    else:
        raise ValueError("Invalid pickle")
