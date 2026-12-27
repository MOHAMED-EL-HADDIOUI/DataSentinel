from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import yaml
from pydantic import ValidationError

from datasentinel_contracts.models import ContractSpec


@dataclass(frozen=True)
class ContractIssue:
    path: str
    message: str
    line: int | None = None
    column: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "message": self.message,
            "line": self.line,
            "column": self.column,
        }


class ContractValidationError(ValueError):
    def __init__(self, issues: list[ContractIssue]) -> None:
        self.issues = issues
        first = issues[0] if issues else ContractIssue("", "Invalid contract")
        super().__init__(f"{first.path or '<root>'}: {first.message}")


class _DuplicateKeyError(yaml.YAMLError):
    def __init__(self, key: Any, mark: yaml.Mark) -> None:
        self.key = key
        self.mark = mark
        super().__init__(f"Duplicate mapping key {key!r}")


class _StrictLoader(yaml.SafeLoader):
    pass


def _construct_mapping(loader: _StrictLoader, node: yaml.MappingNode, deep: bool = False) -> Any:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise _DuplicateKeyError(key, key_node.start_mark)
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def _compose(text: str) -> yaml.Node | None:
    return yaml.compose(text, Loader=_StrictLoader)


def _node_at(root: yaml.Node | None, path: str) -> yaml.Node | None:
    """Walk a composed YAML tree to find the node for a Pydantic error path."""
    if root is None:
        return None
    node: yaml.Node | None = root
    for raw_part in [p for p in path.replace("]", "").replace("[", ".").split(".") if p]:
        if node is None:
            return None
        if isinstance(node, yaml.MappingNode):
            found: yaml.Node | None = None
            for key_node, value_node in node.value:
                if isinstance(key_node, yaml.ScalarNode) and str(key_node.value) == raw_part:
                    found = value_node
                    break
            if found is None:
                return node if not raw_part.isdigit() else None
            node = found
        elif isinstance(node, yaml.SequenceNode):
            if raw_part.isdigit() and int(raw_part) < len(node.value):
                node = node.value[int(raw_part)]
            else:
                return None
        else:
            return node
    return node


def _mark_for(root: yaml.Node | None, path: str) -> tuple[int | None, int | None]:
    parts = [p for p in path.replace("]", "").replace("[", ".").split(".") if p]
    # Try the exact path, then progressively shorter parent paths.
    for length in range(len(parts), 0, -1):
        candidate = ".".join(parts[:length])
        node = _node_at(root, candidate)
        if node is not None and node.start_mark is not None:
            return node.start_mark.line + 1, node.start_mark.column + 1
    if root is not None and root.start_mark is not None:
        return root.start_mark.line + 1, root.start_mark.column + 1
    return None, None


def _format_loc(loc: tuple[Any, ...]) -> str:
    out = ""
    for part in loc:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += ("." if out else "") + str(part)
    return out


def _issues_from_validation_error(
    exc: ValidationError, root: yaml.Node | None
) -> list[ContractIssue]:
    issues: list[ContractIssue] = []
    for err in exc.errors():
        loc = tuple(err.get("loc", ()))
        msg = str(err.get("msg", "Invalid value"))
        path = _format_loc(loc)
        msg = msg.removeprefix("Value error, ")
        if msg.startswith("duplicate_check_id:"):
            remainder = msg[len("duplicate_check_id:") :]
            field, _, tail = remainder.partition(" — ")
            match = re.search(r"again at (checks\[\d+\])", tail)
            target = f"{match.group(1)}.id" if match else path
            path = f"{path}.{target}" if path and target else (target or field or path)
            msg = tail.strip() or f"Duplicate check id '{field}'"
        else:
            # Encode field-level location for unsupported / missing / field errors.
            for prefix in ("unsupported_field:", "missing_field:", "field_error:"):
                if msg.startswith(prefix):
                    remainder = msg[len(prefix) :]
                    field, _, tail = remainder.partition(" — ")
                    if field:
                        path = f"{path}.{field}" if path else field
                        msg = tail.strip() or msg
                    break
        line, column = _mark_for(root, path if path else _format_loc(loc))
        issues.append(ContractIssue(path=path or "contract", message=msg, line=line, column=column))
    return issues


def _with_lines(issues: list[ContractIssue], root: yaml.Node | None) -> list[ContractIssue]:
    enriched: list[ContractIssue] = []
    for issue in issues:
        if issue.line is None:
            line, column = _mark_for(root, issue.path)
            issue = ContractIssue(issue.path, issue.message, line, column)
        enriched.append(issue)
    return enriched


def parse_contract_yaml(text: str) -> ContractSpec:
    """Parse and validate YAML contract text. Raises ContractValidationError."""
    if not isinstance(text, str) or not text.strip():
        raise ContractValidationError([ContractIssue("contract", "Contract document is empty")])
    try:
        root = _compose(text)
        data = yaml.load(text, Loader=_StrictLoader)
    except _DuplicateKeyError as exc:
        raise ContractValidationError(
            [
                ContractIssue(
                    "contract",
                    f"Duplicate key {exc.key!r} in mapping",
                    line=exc.mark.line + 1,
                    column=exc.mark.column + 1,
                )
            ]
        ) from exc
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        problem = getattr(exc, "problem", None) or str(exc)
        raise ContractValidationError(
            [
                ContractIssue(
                    "contract",
                    f"YAML syntax error: {problem}",
                    line=(mark.line + 1) if mark else None,
                    column=(mark.column + 1) if mark else None,
                )
            ]
        ) from exc

    if not isinstance(data, dict):
        raise ContractValidationError(
            _with_lines(
                [ContractIssue("contract", "Contract root must be a mapping")],
                root,
            )
        )
    try:
        return ContractSpec.model_validate(data)
    except ValidationError as exc:
        raise ContractValidationError(_issues_from_validation_error(exc, root)) from exc


def parse_contract_spec(data: dict[str, Any]) -> ContractSpec:
    """Validate a contract already decoded from JSON/YAML."""
    try:
        return ContractSpec.model_validate(data)
    except ValidationError as exc:
        raise ContractValidationError(_issues_from_validation_error(exc, None)) from exc


def parse_contract_json(text: str) -> ContractSpec:
    import json

    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ContractValidationError(
            [
                ContractIssue(
                    "contract",
                    f"JSON syntax error: {exc.msg}",
                    line=exc.lineno,
                    column=exc.colno,
                )
            ]
        ) from exc
    if not isinstance(payload, dict):
        raise ContractValidationError(
            [ContractIssue("contract", "Contract root must be an object")]
        )
    return parse_contract_spec(payload)


def dump_contract_json(spec: ContractSpec) -> dict[str, Any]:
    data = spec.model_dump(mode="json", exclude_none=True)
    data["checks"] = [check.storage_dict() for check in spec.checks]
    return data


class _IndentDumper(yaml.SafeDumper):
    def increase_indent(self, flow: bool = False, indentless: bool = False) -> Any:
        return super().increase_indent(flow, False)


def dump_contract_yaml(spec: ContractSpec) -> str:
    """Serialize a validated contract to YAML using the authoring conventions."""
    data = dump_contract_json(spec)
    # Convert severity back to lowercase for authoring readability.
    for check in data.get("checks", []):
        if "severity" in check:
            check["severity"] = str(check["severity"]).lower()
        for key in list(check.keys()):
            default_pairs = {
                "enabled": True,
                "timeout_seconds": 30.0,
                "allow_null": False,
                "allow_future": True,
                "min_inclusive": True,
                "max_inclusive": True,
                "target": "timestamp",
                "method": "psi",
                "bins": 10,
            }
            if key in default_pairs and check[key] == default_pairs[key]:
                del check[key]
    return yaml.dump(
        data,
        Dumper=_IndentDumper,
        sort_keys=False,
        default_flow_style=False,
        allow_unicode=True,
        width=100,
    )
