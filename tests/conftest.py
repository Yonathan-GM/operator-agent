"""--shard I/N runs every N-th test starting at I. N processes with I = 1..N together run all of them."""


def pytest_addoption(parser):
    parser.addoption("--shard", default="1/1")


def pytest_collection_modifyitems(config, items):
    i, n = map(int, config.getoption("--shard").split("/"))
    assert 1 <= i <= n
    config.hook.pytest_deselected(items=[t for k, t in enumerate(items) if k % n != i - 1])
    items[:] = [t for k, t in enumerate(items) if k % n == i - 1]
