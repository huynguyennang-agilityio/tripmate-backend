"""F11 (code agent's own test): the request duration histogram has bucket bounds in seconds.

The metric's unit is `s`. With the SDK's default bounds (made for milliseconds: 0, 5, 10, ...) a
P95 computed from the buckets reads about 4.75 s at any traffic, so the latency alert would
always fire.
"""

from __future__ import annotations

from typing import Any

from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from app.platform.config import load_settings
from app.platform.logging import Observability

SETTINGS = {
    "DATABASE_URL": "postgresql+asyncpg://u@127.0.0.1:5432/x_test",
    "REDIS_URL": "redis://127.0.0.1:6379/0",
    "RELEASE_VERSION": "f11-buckets",
}


def _points(reader: InMemoryMetricReader) -> list[Any]:
    data = reader.get_metrics_data()
    assert data is not None
    for resource in data.resource_metrics:
        for scope in resource.scope_metrics:
            for metric in scope.metrics:
                if metric.name == "http.server.request.duration":
                    return list(metric.data.data_points)
    raise AssertionError("http.server.request.duration was not recorded")


def test_F11_request_duration_bounds_are_in_seconds_and_a_100_ms_request_is_under_500_ms() -> None:
    reader = InMemoryMetricReader()
    observability = Observability(load_settings(SETTINGS), metric_reader=reader)

    observability.record_request(method="GET", route="/v1/health", status=200, duration_seconds=0.1)

    (point,) = _points(reader)
    bounds = list(point.explicit_bounds)
    assert bounds == [0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.25, 0.5, 0.75, 1, 2.5, 5, 7.5, 10]
    assert 0.5 in bounds
    # The 0.1 s request lands in the bucket whose upper bound is 0.1, not in a bucket above 0.5.
    index = next(i for i, count in enumerate(point.bucket_counts) if count)
    assert bounds[index] == 0.1
