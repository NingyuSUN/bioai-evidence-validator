import socket

import pytest

from biocuration_bench import Evaluator, load_suite
from biocuration_bench.agents import BASELINES, make_baseline, run_agent


@pytest.fixture(autouse=True, scope="session")
def offline():
    def deny(*args, **kwargs):
        raise AssertionError("evaluation attempted a network connection")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket.socket, "connect", deny)
        patch.setattr(socket, "getaddrinfo", deny)
        yield


@pytest.fixture(scope="session")
def suite():
    return load_suite()


@pytest.fixture(scope="session")
def predictions(suite):
    return {
        name: run_agent(make_baseline(name, suite.items, suite.directory / "profiles"), suite.items)
        for name in BASELINES
    }


@pytest.fixture(scope="session")
def scores(suite, predictions):
    evaluator = Evaluator(suite)
    return {name: evaluator.score(rows) for name, rows in predictions.items()}
