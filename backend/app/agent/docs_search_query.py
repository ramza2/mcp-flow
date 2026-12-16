"""Pure, scoped documentation search evidence shared by Selector and Builder."""

from __future__ import annotations

import re
from typing import Any

from app.audit.sanitize import _is_sensitive_key
from app.domain.enums import ParameterProvenance, RiskClass
from app.schemas.structured_request import StructuredRequestV1

# Deliberately narrow documentation-search contract. Do not treat arbitrary
# query-shaped tool inputs or arbitrary analyzer entities as external search text.
_DOCS_QUERY_ENTITY_NAMES = frozenset({
    "os_version", "feature", "documentation_type", "product", "topic",
    "platform", "technology", "version", "keyword", "keywords",
})
_DOCS_QUERY_SAFE_SCHEMA_KEYS = frozenset({
    "type", "description", "title", "default", "minLength", "maxLength",
})
_DOCS_QUERY_SAFE_ROOT_KEYS = frozenset({
    "type", "properties", "required", "additionalProperties",
    "description", "title", "$schema",
})
_DOCS_QUERY_UNSAFE = re.compile(
    r"(?i)(?:https?://|www\.|@|[\x00-\x1f\x7f]|"
    r"\b(?:password|passwd|secret|token|credential|authorization|bearer|"
    r"api[_ -]?key|private[_ -]?key|cookie)\b|"
    r"[A-Za-z0-9_-]{32,}|\[REDACTED\]|\[TRUNCATED\])"
)


# An explicit Korean document-search clause, not a generic raw-request fallback.
# Only the search object is exported; the source and output instruction are
# excluded. Fullmatch prevents dropping additional actions or constraints.
_DOCS_LITERAL_CLAUSE = re.compile(
    r"(?i)(?:Microsoft|마이크로소프트) +공식 +문서에서 +"
    r"(?P<query>[A-Za-z0-9가-힣][A-Za-z0-9가-힣 ._+-]{0,239}?)"
    r"(?:을|를) +검색(?:해 *(?:줘|주세요)|해주세요|하고 +"
    r"(?:(?:주요 +)?(?:설치|설정|사용|구성|업데이트|문제 해결) +절차와 +)?"
    r"참고 +문서 +주소를 +알려 *(?:줘|주세요))[.!]?"
)
_DOCS_LITERAL_SENSITIVE = re.compile(
    r"비밀번호|패스워드|인증정보|인증키|접근키|비밀키|개인정보|"
    r"주민등록|계좌번호|카드번호|전화번호|휴대폰|휴대전화|연락처|"
    r"이메일|여권번호|인증코드|토큰|쿠키|"
    r"(?i:[a-z0-9-]+\.[a-z]{2,63}\b)|"
    r"(?<!\d)\d{6,}(?!\d)|(?<!\d)\d{2,4}[- ]\d{2,4}[- ]\d{3,4}(?!\d)"
)
_DOCS_LITERAL_ACTION = re.compile(
    r"(?:검색|조회|삭제|수정|변경|생성|전송|실행|등록|설치|중지|시작)"
    r"(?:하고|한 +후|한 +다음|해 *줘|해 *주세요|하라)|그리고|그런 +다음"
)


# Unknown labels are never forwarded. Only grounded literal values in the
# independently proven clause can serve as evidence for their recovery.
_DOCS_GROUNDED_LABEL = re.compile(r"[A-Za-z가-힣][A-Za-z0-9가-힣_ -]{0,63}")


def matches_docs_search_clause(raw_request_text: str) -> bool:
    """Recognize the supported shape, not a successful safety proof."""
    return _DOCS_LITERAL_CLAUSE.fullmatch(raw_request_text) is not None


def _recover_literal_docs_clause(
    raw_request_text: str, literal_values: list[str],
) -> str | None:
    """Recover an exact search object, never reconstruct a translated entity."""
    match = _DOCS_LITERAL_CLAUSE.fullmatch(raw_request_text)
    if match is None or _DOCS_LITERAL_SENSITIVE.search(raw_request_text):
        return None
    query = match.group("query")
    if _DOCS_LITERAL_ACTION.search(query):
        return None
    # Require a surviving grounded entity within the extracted search object.
    # No translated or ungrounded entity is used to create the query.
    if not any(value.casefold() in query.casefold() for value in literal_values):
        return None
    return query


def compose_docs_search_query(
    *,
    structured: StructuredRequestV1,
    raw_request_text: str,
    input_schema: Any,
    allow_literal_clause_recovery: bool = False,
    require_literal_clause: bool = False,
    allow_grounded_labels: bool = False,
) -> str | None:
    """Compose only literal, user-supplied documentation search terms.

    All existing schema, provenance, risk and sensitive-text checks apply.
    Recovery is enabled only behind the live docs-tool guard. Prefer the
    complete original search object for a supported clause, even when all
    entities are grounded. The selector may require that independent proof.
    """
    if (
        structured.request_text != raw_request_text
        or structured.needs_clarification
        or any(hint != RiskClass.READ_ONLY for hint in structured.risk_hints)
        or not isinstance(input_schema, dict)
        or set(input_schema) - _DOCS_QUERY_SAFE_ROOT_KEYS
        or input_schema.get("type") not in (None, "object")
        or input_schema.get("required", []) not in ([], ["query"])
        or not 1 <= len(structured.entities) <= 5
    ):
        return None
    props = input_schema.get("properties")
    if not isinstance(props, dict) or set(props) != {"query"}:
        return None
    schema = props["query"]
    if (
        not isinstance(schema, dict)
        or set(schema) - _DOCS_QUERY_SAFE_SCHEMA_KEYS
        or schema.get("type") != "string"
        or schema.get("default") not in (None, "")
    ):
        return None
    # Reject suspicious original text rather than forwarding part of a
    # credential-bearing request merely because an entity had an allowed name.
    if _DOCS_QUERY_UNSAFE.search(raw_request_text):
        return None
    literal_allowed = (
        allow_literal_clause_recovery
        and RiskClass.READ_ONLY in structured.risk_hints
    )
    clause = _DOCS_LITERAL_CLAUSE.fullmatch(raw_request_text)
    grounded_labels_allowed = (
        allow_grounded_labels
        and require_literal_clause
        and literal_allowed
        and structured.risk_hints == [RiskClass.READ_ONLY]
        and clause is not None
    )
    if len(structured.entities) == 1:
        entity = structured.entities[0]
        # Do not broaden recovery to arbitrary single partial entities.
        # One already-complete explicit query needs no synthesis.
        if not (
            grounded_labels_allowed
            and clause is not None
            and entity.name.strip().casefold() == "query"
            and entity.source == ParameterProvenance.USER_EXPLICIT
            and entity.value == clause.group("query")
        ):
            return None
    names: set[str] = set()
    values: list[str] = []
    has_ungrounded_value = False
    used_document_type_alias = False
    raw_cf = raw_request_text.casefold()
    for entity in structured.entities:
        name = entity.name.strip().casefold()
        if name == "document_type":
            used_document_type_alias = True
            name = "documentation_type"
        value = entity.value
        known_name = name in _DOCS_QUERY_ENTITY_NAMES
        if (
            name in names
            or entity.source != ParameterProvenance.USER_EXPLICIT
            or not isinstance(value, str)
            or _is_sensitive_key(name)
            or _DOCS_QUERY_UNSAFE.search(name.replace("_", " "))
            or _DOCS_LITERAL_SENSITIVE.search(name)
        ):
            return None
        if not known_name and not (
            grounded_labels_allowed
            and _DOCS_GROUNDED_LABEL.fullmatch(name)
        ):
            return None
        value = value.strip()
        if (
            not 1 <= len(value) <= 100
            or not value.isprintable()
            or _DOCS_QUERY_UNSAFE.search(value)
        ):
            return None
        if not known_name and (
            clause is None or value.casefold() not in clause.group("query").casefold()
        ):
            return None
        names.add(name)
        if value.casefold() not in raw_cf:
            has_ungrounded_value = True
            continue
        if not any(value.casefold() == seen.casefold() for seen in values):
            values.append(value)
    literal_required = (
        require_literal_clause or has_ungrounded_value or used_document_type_alias
    )
    if literal_required or (
        literal_allowed and _DOCS_LITERAL_CLAUSE.fullmatch(raw_request_text)
    ):
        if not literal_allowed:
            return None
        query = _recover_literal_docs_clause(raw_request_text, values)
        if query is None:
            return None
    else:
        if len(values) < 2:
            return None
        query = " ".join(values)
    minimum = schema.get("minLength", 0)
    maximum = schema.get("maxLength", 240)
    if (
        type(minimum) is not int
        or type(maximum) is not int
        or not 0 <= minimum <= len(query) <= min(maximum, 240)
    ):
        return None
    return query


def recover_complete_docs_search_clause(
    *,
    structured: StructuredRequestV1,
    raw_request_text: str,
    input_schema: Any,
) -> str | None:
    """Prove the complete literal search object, independent of label variation.

    Only the existing full grammar and safety/schema checks may authorize this
    path. Unknown labels must carry literal evidence inside the search object.
    No alias, translated value, or complete user request is sent as a query.
    """
    return compose_docs_search_query(
        structured=structured,
        raw_request_text=raw_request_text,
        input_schema=input_schema,
        allow_literal_clause_recovery=True,
        require_literal_clause=True,
        allow_grounded_labels=True,
    )
