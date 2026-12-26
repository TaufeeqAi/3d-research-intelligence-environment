import threading

from app.application.system.readiness import CallableProbe, ReadinessService
from tests.conftest import StubProbe


def test_ready_only_when_every_probe_passes() -> None:
    assert ReadinessService([StubProbe("a", True), StubProbe("b", True)]).run().ready
    assert not ReadinessService([StubProbe("a", True), StubProbe("b", False)]).run().ready


def test_no_probes_means_ready() -> None:
    assert ReadinessService([]).run().ready


def test_what_most_requests_do_without_is_reported_and_does_not_stop_traffic() -> None:
    probes = [StubProbe("database", True), StubProbe("object_storage", False)]
    report = ReadinessService(probes, optional=("object_storage",)).run()
    assert report.ready
    assert report.checks == {"database": True, "object_storage": False}


class Counted:
    """A dependency that counts how often it is asked, and can hang."""

    def __init__(self) -> None:
        self.asked = 0
        self.healthy = True
        self.answers = threading.Event()
        self.answers.set()

    def __call__(self) -> bool:
        self.asked += 1
        self.answers.wait(5)
        return self.healthy


def test_a_flood_of_health_checks_does_not_reach_the_dependencies() -> None:
    now, database = [0.0], Counted()
    service = ReadinessService(
        [CallableProbe("database", database)], keep_seconds=1, clock=lambda: now[0]
    )
    assert all(service.run().ready for _ in range(100))
    assert database.asked == 1

    database.healthy = False
    now[0] = 1.0
    assert not service.run().ready
    assert database.asked == 2


def test_a_dependency_that_hangs_is_waited_for_by_one_request() -> None:
    now, database = [0.0], Counted()
    service = ReadinessService(
        [CallableProbe("database", database)], keep_seconds=1, clock=lambda: now[0]
    )
    service.run()
    now[0] = 5.0
    database.answers.clear()
    waiting = threading.Thread(target=service.run)
    waiting.start()
    while database.asked < 2:
        pass

    assert service.run().ready  # the report before, at once
    database.answers.set()
    waiting.join(5)
    assert database.asked == 2
