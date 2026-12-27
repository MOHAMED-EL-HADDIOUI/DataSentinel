"""Restricted SQL predicate validation for the custom ``sql_predicate`` rule.

Only a single boolean expression over columns and literals is accepted.
Statements, subqueries, comments, function calls and DDL/DML keywords are
rejected. The expression is still wrapped and used only inside a parameterless
aggregate COUNT query, and every identifier in it is validated.
"""

from __future__ import annotations

import re

_ALLOWED_KEYWORDS = frozenset(
    {
        "AND",
        "OR",
        "NOT",
        "IS",
        "NULL",
        "TRUE",
        "FALSE",
        "IN",
        "BETWEEN",
        "LIKE",
        "ILIKE",
        "SIMILAR",
        "TO",
        "ESCAPE",
        "CASE",
        "WHEN",
        "THEN",
        "ELSE",
        "END",
        "CAST",
        "AS",
        "DATE",
        "TIMESTAMP",
        "INTERVAL",
        "NUMERIC",
        "INTEGER",
        "TEXT",
        "BOOLEAN",
        "DOUBLE",
        "PRECISION",
        "VARCHAR",
    }
)

_TOKEN_RE = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<string>'(?:[^']|'')*')
  | (?P<quoted>"(?:[^"]|"")+")
  | (?P<number>\d+(?:\.\d+)?)
  | (?P<ident>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op><>|!=|<=|>=|\|\||[=<>+\-*/%(),.])
    """,
    re.VERBOSE,
)

_FORBIDDEN_KEYWORDS = frozenset(
    {
        "SELECT",
        "INSERT",
        "UPDATE",
        "DELETE",
        "DROP",
        "ALTER",
        "CREATE",
        "TRUNCATE",
        "GRANT",
        "REVOKE",
        "COPY",
        "UNION",
        "EXCEPT",
        "INTERSECT",
        "FROM",
        "WHERE",
        "JOIN",
        "WITH",
        "INTO",
        "TABLE",
        "SCHEMA",
        "DATABASE",
        "EXECUTE",
        "CALL",
        "DO",
        "SET",
        "RESET",
        "SHOW",
        "EXPLAIN",
        "ANALYZE",
        "VACUUM",
        "LOCK",
        "LISTEN",
        "NOTIFY",
        "PREPARE",
        "COMMENT",
        "REFRESH",
        "ATTACH",
        "DETACH",
        "PRAGMA",
    }
)


def validate_predicate(predicate: str) -> str:
    """Validate a restricted boolean SQL expression or raise ValueError."""
    text = predicate.strip()
    if not text:
        raise ValueError("predicate must not be empty")
    if len(text) > 2000:
        raise ValueError("predicate is too long (max 2000 characters)")
    if "--" in text or "/*" in text or "*/" in text or ";" in text:
        raise ValueError("predicate must not contain comments or statement separators")

    pos = 0
    tokens: list[tuple[str, str]] = []
    while pos < len(text):
        match = _TOKEN_RE.match(text, pos)
        if not match:
            raise ValueError(
                f"predicate contains unsupported character {text[pos]!r} at position {pos + 1}"
            )
        kind = match.lastgroup or ""
        value = match.group(0)
        pos = match.end()
        if kind == "ws":
            continue
        if kind == "ident":
            upper = value.upper()
            if upper in _FORBIDDEN_KEYWORDS:
                raise ValueError(f"keyword {upper} is not allowed in predicates")
            if upper not in _ALLOWED_KEYWORDS:
                # An identifier immediately followed by '(' would be a function call.
                rest = text[pos:].lstrip()
                if rest.startswith("("):
                    raise ValueError(f"function calls are not allowed in predicates: {value}(")
        tokens.append((kind, value))

    if not tokens:
        raise ValueError("predicate must not be empty")

    # Balanced parentheses.
    depth = 0
    for kind, value in tokens:
        if kind == "op" and value == "(":
            depth += 1
        elif kind == "op" and value == ")":
            depth -= 1
            if depth < 0:
                raise ValueError("predicate has unbalanced parentheses")
    if depth != 0:
        raise ValueError("predicate has unbalanced parentheses")

    # Disallow empty IN () and trailing commas in a rough but useful way.
    for i, (kind, value) in enumerate(tokens):
        if kind == "op" and value == "(" and i + 1 < len(tokens) and tokens[i + 1][1] == ")":
            raise ValueError("empty parentheses are not allowed in predicates")

    return text
