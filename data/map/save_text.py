"""Write save and map JSON readably."""

import json

import data.constants as c


def dump_save_text(obj):
    """Serialize save and map JSON readably without one line per value.

    Nested dicts and non-flat lists are indented by SAVE_INDENT spaces. Flat
    primitive lists stay on one line. json.loads reads the same value as from
    json.dumps(obj).
    """
    return _save_text(obj, 0)


# json.dumps builds a new encoder for each call with non-default separators.
_LINE_ENCODER = json.JSONEncoder(separators=(", ", ": "))


def _save_key(key):
    """Write a dictionary key as json.dumps does."""
    if isinstance(key, str):
        return json.dumps(key)
    if key is None or isinstance(key, (bool, int, float)):
        return json.dumps(json.dumps(key))
    raise TypeError(f"keys must be str, int, float, bool or None, not {type(key).__name__}")


def _save_text(value, depth):
    """Format one value, keeping flat primitive lists on one line."""
    if not isinstance(value, (dict, list, tuple)) or not value:
        return json.dumps(value)
    if isinstance(value, (list, tuple)) and all(not isinstance(item, (dict, list, tuple)) for item in value):
        return _LINE_ENCODER.encode(value)
    if isinstance(value, dict):
        opening, closing = "{", "}"
        items = [_save_key(key) + ": " + _save_text(item, depth + 1) for key, item in value.items()]
    else:
        opening, closing = "[", "]"
        items = [_save_text(item, depth + 1) for item in value]
    indent = " " * (c.SAVE_INDENT * depth)
    separator = ",\n" + indent + " " * c.SAVE_INDENT
    return opening + separator[1:] + separator.join(items) + "\n" + indent + closing
