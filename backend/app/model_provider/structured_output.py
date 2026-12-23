"""Server-owned document answer Schema (MCP-ANS-08E, not route authorization).

Only the existing block contract can be requested; neither a profile nor model
output can supply an arbitrary schema. Keep this within the ModelOps STRUCT-01
subset. Schema conformance alone does not establish grounding or permissions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator

DOCUMENT_GENERATION_TOKENS = 1_024
DOCUMENT_MAX_BLOCKS = 48
DOCUMENT_MAX_REFERENCES = 12
COMMAND_REFERENCE_ID = re.compile(r"cmd_[0-9]{2}", re.ASCII)

# Simple character-class regex, not a lookaround or a shell grammar.
# Reserve grave accents and tildes (including full-width variants) for the
# server renderer. Length, normalization and all semantic checks remain in
# the existing renderer; STRUCT-01 forbids combining pattern with length.
_PLAIN_TEXT_PATTERN = "^[^`~｀～]+$"


def _closed_object(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


@dataclass(frozen=True, slots=True)
class DocumentAnswerSchema:
    """Immutable, request-local selection contract; contains no command literals."""

    reference_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        ids = self.reference_ids
        if (
            type(ids) is not tuple
            or len(ids) > DOCUMENT_MAX_REFERENCES
            or any(
                type(item) is not str or not COMMAND_REFERENCE_ID.fullmatch(item)
                for item in ids
            )
            or len(set(ids)) != len(ids)
        ):
            raise ValueError("Invalid document answer reference catalog.")

    def schema(self) -> dict[str, Any]:
        text = _closed_object({
            "type": {"type": "string", "enum": ["text"]},
            "text": {"type": "string", "pattern": _PLAIN_TEXT_PATTERN},
        })
        items = text
        if self.reference_ids:
            reference = _closed_object({
                "type": {"type": "string", "enum": ["command_ref"]},
                "id": {"type": "string", "enum": list(self.reference_ids)},
            })
            # Disjoint discriminators and closed alternatives. No empty enum,
            # unsupported uniqueItems, external refs or arbitrary schema input.
            items = {"oneOf": [text, reference]}
        return _closed_object({
            "blocks": {
                "type": "array",
                "items": items,
                "minItems": 1,
                "maxItems": DOCUMENT_MAX_BLOCKS,
            },
        })

    def response_format(self) -> dict[str, Any]:
        return {
            "type": "json_schema",
            "json_schema": {
                "name": "mcpflow_document_answer",
                "strict": True,
                "schema": self.schema(),
            },
        }

    def accepts(self, payload: Any) -> bool:
        """Independent local validation, never log the instance or errors."""
        return Draft202012Validator(self.schema()).is_valid(payload)
