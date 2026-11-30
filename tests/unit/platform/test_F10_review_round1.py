"""F10 round 1 review fixes (not locked): log lines never hold exception text, a header value
with a control character stops start-up, and the metric method label stays bounded."""

from __future__ import annotations

import json
import logging

import pytest

from app.platform.config import parse_otlp_headers
from app.platform.logging import Observability, configure_logging

EMAIL = "ana@example.com"


def test_F10_R1_1_logger_exception_renders_no_exception_text(capsys) -> None:
    configure_logging()
    try:
        raise ValueError(f"Key (email)=({EMAIL}) already exists")
    except ValueError:
        logging.getLogger("tripmate.test").exception("stdlib failure")
        import structlog

        structlog.get_logger("tripmate.test").exception("structlog failure")
    out = capsys.readouterr().out
    assert EMAIL not in out
    assert "already exists" not in out
    lines = [json.loads(line) for line in out.splitlines() if line.strip()]
    assert len(lines) == 2
    for line in lines:
        assert line["exception_type"] == "ValueError"
        assert line["exception_frames"]
        assert "exception" not in line


@pytest.mark.parametrize("value", ["a=b%0Dc", "a=b%0Ac", "a=b%00c", "k=v,a=%1Fb"])
def test_F10_R1_L5_otlp_header_value_with_control_character_is_rejected(value) -> None:
    with pytest.raises(ValueError) as caught:
        parse_otlp_headers(value)
    assert "b" not in str(caught.value).replace("both", "")  # fixed text, no value echoed


def test_F10_R1_L2_non_standard_method_is_one_label() -> None:
    seen: list[dict] = []

    class _Histogram:
        def record(self, value, attributes) -> None:
            seen.append(attributes)

    observability = object.__new__(Observability)
    observability._request_duration = _Histogram()  # type: ignore[attr-defined]
    for method in ("GET", "BREW", "x-" + "a" * 50):
        observability.record_request(method=method, route=None, status=200, duration_seconds=0.1)
    assert [a["http.request.method"] for a in seen] == ["GET", "_OTHER", "_OTHER"]
