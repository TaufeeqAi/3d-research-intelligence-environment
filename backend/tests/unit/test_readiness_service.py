from app.application.system.readiness import ReadinessService
from tests.conftest import StubProbe


def test_ready_only_when_every_probe_passes() -> None:
    assert ReadinessService([StubProbe("a", True), StubProbe("b", True)]).run().ready
    assert not ReadinessService([StubProbe("a", True), StubProbe("b", False)]).run().ready


def test_no_probes_means_ready() -> None:
    assert ReadinessService([]).run().ready
