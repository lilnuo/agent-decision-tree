"""Zero-dependency YAML loader (uses PyYAML when installed, clean subset parser otherwise)."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any


def _strip_comment(line: str) -> str:
    in_single = False
    in_double = False
    for idx, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx].rstrip()
    return line.rstrip()


def _parse_scalar(raw: str) -> Any:
    val = raw.strip()
    if val in ("null", "Null", "NULL", "~", ""):
        return None
    if val in ("true", "True", "TRUE"):
        return True
    if val in ("false", "False", "FALSE"):
        return False
    if (val.startswith("[") and val.endswith("]")) or (
        val.startswith("{") and val.endswith("}")
    ):
        try:
            return json.loads(val)
        except json.JSONDecodeError:
            return ast.literal_eval(val)
    if (val.startswith('"') and val.endswith('"')) or (
        val.startswith("'") and val.endswith("'")
    ):
        return ast.literal_eval(val)
    try:
        return int(val)
    except ValueError:
        pass
    try:
        return float(val)
    except ValueError:
        return val


def _split_key_val(text: str) -> tuple[str, str]:
    in_single = False
    in_double = False
    for idx, ch in enumerate(text):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == ":" and not in_single and not in_double:
            if idx + 1 == len(text) or text[idx + 1].isspace():
                return text[:idx].strip(), text[idx + 1 :].strip()
    raise ValueError(f"Invalid YAML mapping line: {text!r}")


def _parse_block(lines: list[tuple[int, str]], index: int, base_indent: int) -> tuple[Any, int]:
    if index >= len(lines):
        return None, index

    indent, content = lines[index]
    if content.startswith("- ") or content == "-":
        items: list[Any] = []
        while index < len(lines):
            cur_indent, cur_text = lines[index]
            if cur_indent < base_indent:
                break
            if cur_indent != base_indent or not (cur_text.startswith("- ") or cur_text == "-"):
                break
            rest = cur_text[1:].strip()
            index += 1
            if not rest:
                if index < len(lines) and lines[index][0] > cur_indent:
                    item, index = _parse_block(lines, index, lines[index][0])
                    items.append(item)
                else:
                    items.append(None)
            elif ":" in rest and not (
                rest.startswith('"') or rest.startswith("'") or rest.startswith("[")
            ):
                k, v = _split_key_val(rest)
                obj: dict[str, Any] = {}
                if v:
                    obj[k] = _parse_scalar(v)
                else:
                    if index < len(lines) and lines[index][0] > cur_indent + 2:
                        obj[k], index = _parse_block(lines, index, lines[index][0])
                    else:
                        obj[k] = None
                while index < len(lines) and lines[index][0] > cur_indent:
                    sub_indent = lines[index][0]
                    sub_obj, index = _parse_block(lines, index, sub_indent)
                    if isinstance(sub_obj, dict):
                        obj.update(sub_obj)
                    else:
                        break
                items.append(obj)
            else:
                items.append(_parse_scalar(rest))
        return items, index

    mapping: dict[str, Any] = {}
    while index < len(lines):
        cur_indent, cur_text = lines[index]
        if cur_indent < base_indent:
            break
        if cur_indent > base_indent:
            raise ValueError(f"Unexpected indentation at line: {cur_text!r}")
        if cur_text.startswith("- ") or cur_text == "-":
            break
        key, val_str = _split_key_val(cur_text)
        index += 1
        if val_str:
            mapping[key] = _parse_scalar(val_str)
        else:
            if index < len(lines) and lines[index][0] > cur_indent:
                child, index = _parse_block(lines, index, lines[index][0])
                mapping[key] = child
            else:
                mapping[key] = None
    return mapping, index


def load_yaml_text(text: str) -> Any:
    try:
        import yaml  # type: ignore

        return yaml.safe_load(text)
    except ImportError:
        pass

    stripped = text.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        return json.loads(text)

    cleaned: list[tuple[int, str]] = []
    for raw_line in text.splitlines():
        no_comment = _strip_comment(raw_line)
        if not no_comment.strip():
            continue
        indent = len(no_comment) - len(no_comment.lstrip(" "))
        cleaned.append((indent, no_comment.strip()))

    if not cleaned:
        return {}
    result, _ = _parse_block(cleaned, 0, cleaned[0][0])
    return result


def load_yaml_file(path: str | Path) -> Any:
    return load_yaml_text(Path(path).read_text(encoding="utf-8"))
