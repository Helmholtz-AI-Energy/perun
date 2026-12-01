import random
from unittest.mock import MagicMock

from hypothesis import given
from hypothesis import strategies as st

from perun.comm import Comm
from perun.coordination import assign_sensors, get_host_rank_dict


@given(
    hostnames=st.lists(
        st.tuples(st.text(), st.integers(min_value=1, max_value=5)), min_size=1
    ),
    available_sensors=st.dictionaries(st.text(), st.tuples(st.text(), st.text())),
)
def test_assign_sensors(hostnames, available_sensors):
    # First test get_host_rank_dict
    hostnames_list = []
    for hostname, n in hostnames:
        hostnames_list.extend([hostname] * n)

    world_size = len(hostnames_list)
    comm = MagicMock(spec=Comm)
    comm.get_rank = MagicMock(return_value=random.randint(0, world_size - 1))
    comm.get_size = MagicMock(return_value=world_size)
    comm.allgather = MagicMock(
        return_value=[(hostnames_list[rank], rank) for rank in range(world_size)]
    )

    host_rank_dict_result = get_host_rank_dict(comm, hostnames_list[comm.get_rank()])

    assert isinstance(host_rank_dict_result, dict)

    assigned_ranks = set()
    for key, value in host_rank_dict_result.items():
        assert isinstance(key, str)
        assert isinstance(value, list)
        assert all(isinstance(rank, int) for rank in value)
        # Ensure that the ranks are unique across all hostnames, and are within the world size
        for rank in value:
            assert rank not in assigned_ranks
            assigned_ranks.add(rank)
            assert rank < world_size
            assert rank >= 0

    comm.get_rank.assert_called()
    comm.allgather.assert_called()

    g_available_sensors = [available_sensors for _ in range(world_size)]

    assigned_sensors_result = assign_sensors(host_rank_dict_result, g_available_sensors)
    assert isinstance(assigned_sensors_result, list)
    assert len(assigned_sensors_result) == world_size

    # Ensure that only the first rank of each host has sensors assigned
    for hostname, ranks in host_rank_dict_result.items():
        for rank in ranks:
            if rank == min(ranks):
                assert assigned_sensors_result[rank] == available_sensors
            else:
                assert assigned_sensors_result[rank] == {}
