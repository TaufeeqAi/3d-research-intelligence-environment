"""The dashboards and alert rules ask for metrics that the code really writes.

A metric that was renamed leaves an empty panel and an alert that never fires, and nobody notices
either. So every query in infrastructure/observability is compared with the catalogue, and every
alert must lead somewhere: to a runbook, to a dashboard, and to a test of the rule itself
(promtool runs those in .github/workflows/observability.yml).
"""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]
from fastapi import FastAPI

from app.api.telemetry import route_templates
from app.application.observation import Step
from app.core.metrics import CATALOGUE, Kind, Metric
from app.core.redaction import SPAN_ATTRIBUTES

REPOSITORY = Path(__file__).resolve().parents[3]
INFRASTRUCTURE = REPOSITORY / "infrastructure"
STACK = INFRASTRUCTURE / "observability"
RUNBOOKS = REPOSITORY / "docs" / "operations" / "runbooks"

_NAME = re.compile(r"\bresearch_[a-z_]+\b")
_SELECTOR = re.compile(r"\b(research_[a-z_]+)\{([^}]*)\}")
_MATCHER = re.compile(r"(\w+)\s*(=~|!~|!=|=)\s*\"([^\"]*)\"")
_BY = re.compile(r"\bby\s*\(([^)]*)\)")
_RECORDED = re.compile(r"\bresearch:[a-z0-9_:]+")
_SPAN_ATTRIBUTE = re.compile(r"\bspan\.([a-z_.]+)")
_SPAN_NAME = re.compile(r"\bname=\"([^\"]+)\"")
# Metrics of the collector and of Qdrant, by the names they arrived under when the stack ran.
_OTHER_METRICS = {
    "system_filesystem_usage",
    "memory_resident_bytes",
    "collection_points",
    "collection_running_optimizations",
}
_OTHER_NAME = re.compile(r"\b(?:system|memory|collection)_[a-z_]+\b")
# Labels that Prometheus, the collector or another exporter adds.
_OTHER_LABELS = {"le", "job", "instance", "mountpoint", "exporter"}
_SPANS = {*(step.value for step in Step), "outbox.deliver", "model.call"}


def _yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


RULES = [
    rule
    for path in sorted((STACK / "prometheus" / "rules").glob("*.yaml"))
    for group in _yaml(path)["groups"]
    for rule in group["rules"]
]
ALERTS = {rule["alert"]: rule for rule in RULES if "alert" in rule}
RECORDED = {rule["record"] for rule in RULES if "record" in rule}
DASHBOARDS = {
    path.stem: json.loads(path.read_text(encoding="utf-8"))
    for path in sorted((STACK / "grafana" / "dashboards").glob("*.json"))
}


def _panel_queries(source: str) -> Iterator[tuple[str, str]]:
    for name, dashboard in DASHBOARDS.items():
        for panel in dashboard["panels"]:
            for target in panel.get("targets", ()):
                if target["datasource"]["uid"] == source:
                    yield f"{name}: {panel['title']}", target.get("expr") or target["query"]


QUERIES = [
    *((rule.get("alert") or rule["record"], rule["expr"]) for rule in RULES),
    *_panel_queries("prometheus"),
]


def _metric(name: str) -> Metric | None:
    """The catalogue entry a series name belongs to."""
    if name in CATALOGUE:
        found = CATALOGUE[name]
        return None if found.kind is Kind.HISTOGRAM else found
    base = re.sub(r"_(bucket|sum|count)$", "", name)
    histogram = CATALOGUE.get(base) if base != name else None
    return histogram if histogram and histogram.kind is Kind.HISTOGRAM else None


# ------------------------------------------------------------------------------------- queries
@pytest.mark.parametrize(("place", "query"), QUERIES, ids=[place for place, _ in QUERIES])
def test_a_query_asks_for_metrics_and_labels_that_exist(place: str, query: str) -> None:
    asked = {name: _metric(name) for name in _NAME.findall(query)}
    assert [name for name, metric in asked.items() if metric is None] == []
    assert set(_RECORDED.findall(query)) <= RECORDED
    assert set(_OTHER_NAME.findall(query)) <= _OTHER_METRICS

    labels = {label.name for metric in asked.values() if metric for label in metric.labels}
    for group in _BY.findall(query):
        wanted = {name.strip() for name in group.split(",")}
        if asked:
            assert wanted <= labels | _OTHER_LABELS

    for name, matchers in _SELECTOR.findall(query):
        metric = asked[name]
        assert metric is not None
        known = {label.name: label.values for label in metric.labels}
        for label, operator, value in _MATCHER.findall(matchers):
            if label in _OTHER_LABELS:
                continue
            assert label in known
            values = known[label]
            if values is not None:
                chosen = value.split("|") if "~" in operator else [value]
                assert set(chosen) <= values


def _alternatives(pattern: str) -> list[str]:
    """``a|b/(c|d)`` as ``a``, ``b/c`` and ``b/d``."""
    found = []
    for part in re.findall(r"(?:[^|(]|\([^)]*\))+", pattern):
        group = re.fullmatch(r"([^(]*)\(([^)]*)\)", part)
        found += [group[1] + choice for choice in group[2].split("|")] if group else [part]
    return found


def test_the_routes_that_queries_leave_out_exist(app: FastAPI) -> None:
    """Otherwise a service level starts to count what it should not, or the other way round."""
    routes = route_templates(app).values()
    patterns = {
        value
        for _, query in QUERIES
        for _, matchers in _SELECTOR.findall(query)
        for label, _, value in _MATCHER.findall(matchers)
        if label == "route"
    }
    assert patterns
    for pattern in patterns:
        for alternative in _alternatives(pattern):
            assert any(re.fullmatch(alternative, route) for route in routes), alternative


def test_the_queries_were_found() -> None:
    assert len(QUERIES) > 80


def test_every_metric_is_used_by_a_dashboard_or_an_alert() -> None:
    used = {
        metric.name
        for _, query in QUERIES
        for name in _NAME.findall(query)
        if (metric := _metric(name)) is not None
    }
    assert set(CATALOGUE) - used == set()


@pytest.mark.parametrize(("place", "query"), list(_panel_queries("tempo")))
def test_a_trace_query_asks_for_spans_that_are_exported(place: str, query: str) -> None:
    assert set(_SPAN_NAME.findall(query)) <= _SPANS
    assert set(_SPAN_ATTRIBUTE.findall(query)) <= SPAN_ATTRIBUTES


# -------------------------------------------------------------------------------------- alerts
@pytest.mark.parametrize("name", ALERTS)
def test_an_alert_says_what_is_wrong_and_what_to_do(name: str) -> None:
    alert = ALERTS[name]
    assert alert["labels"]["severity"] in ("critical", "warning")
    notes = alert["annotations"]
    assert notes["summary"].endswith(".")
    assert notes["description"].endswith(".")

    base, _, page = notes["runbook_url"].rpartition("/")
    assert base == "{{ $externalLabels.runbooks }}"
    runbook = (RUNBOOKS / page).read_text(encoding="utf-8")
    assert name in runbook

    uids = {dashboard["uid"] for dashboard in DASHBOARDS.values()}
    assert notes["dashboard_url"].removeprefix("{{ $externalLabels.grafana }}/d/") in uids


def test_every_alert_has_a_test_of_its_own() -> None:
    tested = "".join(
        path.read_text(encoding="utf-8") for path in (STACK / "prometheus" / "tests").glob("*.yaml")
    )
    assert [name for name in ALERTS if not re.search(rf"\b{name}\b", tested)] == []


def _anchor(heading: str) -> str:
    return re.sub(r"[^\w -]", "", heading.strip().lower()).replace(" ", "-")


def test_links_between_the_pages_for_operators_lead_somewhere() -> None:
    for page in RUNBOOKS.parent.rglob("*.md"):
        content = page.read_text(encoding="utf-8")
        for target, anchor in re.findall(r"\]\((?!http)([^)#]*)(?:#([^)]+))?\)", content):
            linked = (page.parent / target).resolve() if target else page
            assert linked.exists(), f"{page.name}: {target}"
            if anchor:
                headings = re.findall(r"^#+ (.+)$", linked.read_text(encoding="utf-8"), re.M)
                assert anchor in map(_anchor, headings), f"{page.name}: {target}#{anchor}"


# ---------------------------------------------------------------------------------- dashboards
def test_the_dashboards_that_were_asked_for_exist() -> None:
    assert set(DASHBOARDS) == {
        "service-levels", "api", "ingestion", "retrieval", "projections", "answers", "models",
        "storage", "workers", "evaluation",
    }  # fmt: skip


def test_dashboards_use_the_provisioned_stores_and_explain_their_panels() -> None:
    provisioned = _yaml(STACK / "grafana" / "provisioning" / "datasources" / "datasources.yaml")
    stores = {source["uid"] for source in provisioned["datasources"]}
    for name, dashboard in DASHBOARDS.items():
        assert dashboard["uid"] == f"research-{name}"
        for panel in dashboard["panels"]:
            assert panel["description"], (name, panel["title"])
            for target in panel.get("targets", ()):
                assert target["datasource"]["uid"] in stores


@pytest.mark.parametrize(
    "measured",
    [
        "research:http_errors:ratio_rate1h",
        "research:http_acknowledgement:p95_30m",
        "research:retrieval:p95_30m",
        "research:answer_first_event:p95_30m",
    ],
)
def test_every_service_level_has_a_panel_and_an_alert(measured: str) -> None:
    assert any(measured in rule["expr"] for rule in ALERTS.values())
    assert any(measured in query for place, query in QUERIES if place.startswith("service-levels"))


# --------------------------------------------------------------------------------------- stack
def test_telemetry_is_deleted_after_its_retention_period() -> None:
    """SEC-OB-4. The periods are explained in docs/operations/observability.md."""
    loki, tempo = _yaml(STACK / "loki.yaml"), _yaml(STACK / "tempo.yaml")
    prometheus = _yaml(INFRASTRUCTURE / "compose.observability.yaml")["services"]["prometheus"]

    assert loki["limits_config"]["retention_period"] == "336h"
    assert loki["compactor"]["retention_enabled"] is True
    assert tempo["compactor"]["compaction"]["block_retention"] == "168h"
    assert "--storage.tsdb.retention.time=31d" in prometheus["command"]


def test_only_grafana_can_be_reached_and_it_asks_for_a_login() -> None:
    """SEC-OB-2. Prometheus, Tempo and Loki have no login of their own."""
    compose = _yaml(INFRASTRUCTURE / "compose.observability.yaml")
    services = compose["services"]
    assert compose["networks"]["telemetry"]["internal"] is True
    for store in ("prometheus", "tempo", "loki"):
        assert "ports" not in services[store]
        assert services[store]["networks"] == ["telemetry"]
    assert [port.split(":")[0] for port in services["grafana"]["ports"]] == ["127.0.0.1"]
    assert services["grafana"]["environment"]["GF_AUTH_ANONYMOUS_ENABLED"] == "false"


def test_the_stack_is_optional_pinned_and_limited() -> None:
    services = _yaml(INFRASTRUCTURE / "compose.observability.yaml")["services"]
    for name in ("prometheus", "tempo", "loki", "grafana"):
        assert services[name]["profiles"] == ["observability"]
        assert re.search(r":v?\d+\.\d+\.\d+$", services[name]["image"])
        assert services[name]["mem_limit"]
