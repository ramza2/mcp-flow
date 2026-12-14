"""Unit helpers for Agent Run chat-result projection."""

from __future__ import annotations

from app.services.agent_run_chat_result import (
    CHAT_EVIDENCE_MAX_BYTES,
    _bounded_schema_evidence,
    _extract_pets_list,
    _is_factory_runtime_wrapper,
    _project_pets,
    _public_result_details,
    _schema_declared_evidence,
    _schema_validation_payload,
    _utf8_json_size,
)


def test_project_pets_direct_alpha_beta() -> None:
    items = _project_pets(
        {
            "pets": [
                {"id": 1, "name": "Alpha", "status": "available"},
                {"id": 2, "name": "Beta", "status": "pending"},
                {"id": 3, "name": "Gamma"},
            ]
        }
    )
    assert items is not None
    assert [(i.name, i.status) for i in items] == [
        ("Alpha", "available"),
        ("Beta", "pending"),
    ]


def test_project_pets_factory_wrapper_body_pets() -> None:
    items = _project_pets(
        {
            "ok": True,
            "http_status": 200,
            "latency_ms": 12,
            "protocol_version": "2026-07-28",
            "body": {
                "pets": [
                    {"id": 1, "name": "Alpha", "status": "available"},
                    {"id": 2, "name": "Beta", "status": "pending"},
                ]
            },
        }
    )
    assert items is not None
    assert [(i.name, i.status) for i in items] == [
        ("Alpha", "available"),
        ("Beta", "pending"),
    ]


def test_project_pets_rejects_failed_factory_upstream() -> None:
    assert (
        _project_pets(
            {
                "ok": False,
                "http_status": 500,
                "body": {
                    "pets": [{"name": "Alpha", "status": "available"}],
                },
            }
        )
        is None
    )
    assert (
        _extract_pets_list(
            {
                "ok": True,
                "http_status": 404,
                "body": {"pets": [{"name": "Alpha", "status": "available"}]},
            }
        )
        is None
    )


def test_project_pets_rejects_non_pets_shape() -> None:
    assert _project_pets({"items": [{"name": "Alpha", "status": "available"}]}) is None
    assert _project_pets(None) is None
    assert _project_pets({"pets": "nope"}) is None


def test_project_single_pet_direct() -> None:
    items = _project_pets({"id": 1, "name": "Alpha", "status": "available"})
    assert items is not None
    assert [(i.name, i.status) for i in items] == [("Alpha", "available")]


def test_project_single_pet_factory_body() -> None:
    items = _project_pets(
        {
            "ok": True,
            "http_status": 200,
            "body": {"id": 1, "name": "Alpha", "status": "available"},
        }
    )
    assert items is not None
    assert [(i.name, i.status) for i in items] == [("Alpha", "available")]
    assert _project_pets({"ok": True, "http_status": 200, "body": {"items": []}}) is None


def test_factory_wrapper_detection_and_schema_payload() -> None:
    wrapper = {
        "ok": True,
        "http_status": 200,
        "body": {"pets": [{"name": "Alpha", "status": "available"}]},
    }
    assert _is_factory_runtime_wrapper(wrapper) is True
    assert _schema_validation_payload(wrapper) == wrapper["body"]
    assert _schema_validation_payload({"pets": []}) == {"pets": []}


def test_schema_declared_evidence_nested_pet_fields_only() -> None:
    schema = {
        "type": "object",
        "properties": {
            "id": {"type": "integer"},
            "name": {"type": "string"},
            "status": {"type": "string"},
            "api_key": {"type": "string"},
        },
    }
    raw = {
        "id": 1, "name": "Alpha", "status": "available",
        "api_key": "NOT_FOR_MODEL", "undocumented": "NOT_FOR_MODEL",
    }
    safe = _schema_declared_evidence(raw, schema)
    assert safe == {"id": 1, "name": "Alpha", "status": "available"}
    assert "NOT_FOR_MODEL" not in str(safe)


_DOCUMENT_SCHEMA = {
    "type": "object",
    "required": ["results"],
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "content": {"type": "string"},
                    "title": {"type": "string"},
                    "contentUrl": {"type": ["string", "null"]},
                    "api_key": {"type": "string"},
                    "metadata": {"type": "string"},
                    "requestState": {"type": "string"},
                },
            },
        },
    },
}


def test_large_document_projection_retains_ranked_rows_under_utf8_budget() -> None:
    raw = {"results": [
        {
            "title": f"WSL guide {i}",
            "content": ("한글 문서 내용과 이스케이프 \\ \" " * 500),
            "contentUrl": f"https://learn.microsoft.com/docs/{i}",
            "api_key": "NEVER_SEND_CREDENTIAL",
            "metadata": "NEVER_SEND_META",
            "requestState": "NEVER_SEND_STATE",
            "undeclared": "NEVER_SEND_UNKNOWN",
        }
        for i in range(10)
    ]}
    original_size = _utf8_json_size(raw)
    assert original_size > CHAT_EVIDENCE_MAX_BYTES
    safe, truncated = _bounded_schema_evidence(raw, _DOCUMENT_SCHEMA)
    assert truncated
    assert safe is not None
    assert 1 < len(safe["results"]) < 10
    assert _utf8_json_size(safe) <= CHAT_EVIDENCE_MAX_BYTES
    for index, item in enumerate(safe["results"]):
        assert item["title"] == f"WSL guide {index}"
        assert item["contentUrl"] == raw["results"][index]["contentUrl"]
        assert raw["results"][index]["content"].startswith(item["content"])
        assert 0 < len(item["content"]) <= 400
    assert "NEVER_SEND" not in str(safe)
    assert _utf8_json_size(raw) == original_size


def test_projection_does_not_slice_or_forward_unsafe_urls() -> None:
    urls = [
        "https://user:password@example.org/doc",
        "https://example.org/doc?token=private",
        "https://example.org/doc#private",
        "https://example.org/" + "a" * 500,
        "javascript:alert(1)",
        " https://example.org/doc",
        "https://example.org/\\invalid",
        "https://example.org/\ninvalid",
    ]
    for url in urls:
        safe, _ = _bounded_schema_evidence(
            {"results": [{"title": "Guide", "contentUrl": url}]}, _DOCUMENT_SCHEMA,
        )
        assert safe == {"results": [{"title": "Guide"}]}


def test_empty_and_redacted_results_do_not_invent_evidence() -> None:
    assert _bounded_schema_evidence({"results": []}, _DOCUMENT_SCHEMA) == (None, False)
    safe, _ = _bounded_schema_evidence({
        "results": [{"content": "prefix [REDACTED] suffix"}],
    }, _DOCUMENT_SCHEMA)
    assert safe is None


def test_projection_preserves_zero_false_and_ignores_unsupported_schema() -> None:
    schema = {"type": "object", "properties": {
        "count": {"type": "integer"},
        "enabled": {"type": "boolean"},
        "opaque": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
    }}
    safe, truncated = _bounded_schema_evidence(
        {"count": 0, "enabled": False, "opaque": "unknown"}, schema,
    )
    assert safe == {"count": 0, "enabled": False}
    assert not truncated


def test_public_details_allowlisted_complete_rows() -> None:
    raw = {"results": [
        {"title": "WSL guide", "contentUrl": "https://learn.microsoft.com/docs/1",
         "content": "HIDDEN_BODY", "metadata": "HIDDEN_META", "api_key": "HIDDEN_KEY",
         "unknown": "HIDDEN_UNKNOWN"},
        {"title": "password: hidden", "contentUrl": "https://example.org/?token=hidden"},
        {"title": "x" * 201, "contentUrl": "https://example.org/%73ecret"},
    ]}
    assert _public_result_details(raw, _DOCUMENT_SCHEMA) == [
        {"title": "WSL guide", "url": "https://learn.microsoft.com/docs/1"},
    ]
    assert _public_result_details(raw, None) == []


def test_public_details_respects_schema_annotations_and_limits() -> None:
    schema = {"type": "object", "properties": {
        "title": {"type": "string", "writeOnly": True},
        "count": {"type": "integer"},
        "results": {"type": "array", "items": {"type": "object", "properties": {
            "title": {"type": "string"},
            "name": {"type": "string", "x-sensitive": True},
        }}},
    }}
    raw = {"title": "HIDDEN", "count": 0, "results": [
        {"title": f"문서 {i}", "name": "HIDDEN"} for i in range(30)
    ]}
    rows = _public_result_details(raw, schema)
    assert rows[0] == {"count": "0"}
    assert rows[1] == {"title": "문서 0"}
    assert len(rows) == 10
    assert "HIDDEN" not in str(rows)
    assert _utf8_json_size(rows) <= CHAT_EVIDENCE_MAX_BYTES
