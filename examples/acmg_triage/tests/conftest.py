import socket

import pytest

from acmg_triage.benchmark import load_vignettes
from acmg_triage.evidence import EvidenceGate
from acmg_triage.io import load_catalog


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def reject(*args, **kwargs):
        pytest.fail("Network access during an offline test")

    monkeypatch.setattr(socket, "getaddrinfo", reject)
    monkeypatch.setattr(socket.socket, "connect", reject)
    monkeypatch.setattr(socket.socket, "connect_ex", reject)


@pytest.fixture(scope="session")
def cases():
    return {v.case.id: v.case for v in load_vignettes()}


@pytest.fixture(scope="session")
def catalog():
    return load_catalog()


@pytest.fixture(scope="session")
def gate(catalog):
    return EvidenceGate(catalog)
