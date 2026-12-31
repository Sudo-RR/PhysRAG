"""A lookup's arguments as an agent sends them, checked against one JSON Schema.

``physrag mcp`` and ``physrag serve`` both take them, so both refuse the same arguments in
the same words.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, cast

from jsonschema import Draft202012Validator, ValidationError

from physrag.lookup.engine import MAX_QUERY_CHARS
from physrag.lookup.order import MAX_PER_LIBRARY, LookupOrder

_MAX_PROBLEM_CHARS: Final = 200
# Agents ask through the tool: in the agent test of 28 December 2026 a small model asked for the
# command line's 50 in 26 of 140 calls, about 150 hits with their statements. The ranked lookup
# orders 30 candidates a library, so beyond 20 more hits mostly cost context.
MAX_AGENT_PER_LIBRARY: Final = 20


class ArgumentsInvalid(ValueError):
    """The arguments do not fit the schema. The message says where, and why."""


@dataclass(frozen=True, slots=True)
class LookupArguments:
    """Arguments that fit the schema."""

    query: str
    mathematics: bool
    per_library: int | None


def _explain(problem: ValidationError) -> str:
    """Where the arguments are wrong, and why, without echoing a long value back."""
    where = ".".join(str(part) for part in problem.absolute_path) or "arguments"
    text = problem.message
    if len(text) > _MAX_PROBLEM_CHARS:
        text = f"fails {problem.validator} {problem.validator_value!r}"[:_MAX_PROBLEM_CHARS]
    return f"{where}: {text}"


class Arguments:
    """The schema of a lookup's arguments under ``order``, and the check against it."""

    def __init__(self, order: LookupOrder) -> None:
        first = next(lib.name for lib in order.libraries if lib.id == order.mathematics_first)
        self.schema: dict[str, Any] = {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": MAX_QUERY_CHARS,
                    "description": "A declaration's full name, or words describing it.",
                },
                "maths": {
                    "type": "boolean",
                    "description": f"True for a mathematics question: {first} comes first.",
                },
                "per_library": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": min(MAX_AGENT_PER_LIBRARY, MAX_PER_LIBRARY),
                    "description": (
                        f"Hits per library (default {order.per_library}). Each hit carries its "
                        "statement, so more hits make a longer answer: ask for more only when "
                        "the first hits hold nothing close."
                    ),
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        }
        self._validator = Draft202012Validator(self.schema)

    def parse(self, arguments: object) -> LookupArguments:
        """The arguments, checked. Raises :class:`ArgumentsInvalid` naming every problem."""
        problems = sorted(
            self._validator.iter_errors(arguments),
            key=lambda problem: [str(part) for part in problem.absolute_path],
        )
        if problems:
            raise ArgumentsInvalid("; ".join(_explain(problem) for problem in problems))
        given = cast(dict[str, Any], arguments)  # the schema admits only an object
        per_library = given.get("per_library")
        return LookupArguments(
            query=given["query"],
            mathematics=given.get("maths", False),
            # JSON Schema counts 2.0 as an integer; the lookup needs a whole number.
            per_library=None if per_library is None else int(per_library),
        )
