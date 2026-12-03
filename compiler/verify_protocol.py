"""Strict JSON and effect-free scalar observation protocol for F0 verifiers."""

import json


def exact(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(exact(actual[k], v) for k, v in expected.items())
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(exact(a, b) for a, b in zip(actual, expected))
    return actual == expected


def decode(output, failure):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"duplicate JSON key {key}")
            result[key] = value
        return result
    def constant(value):
        raise ValueError(f"non-finite JSON number {value}")
    try:
        return json.loads(output, object_pairs_hook=pairs, parse_constant=constant)
    except ValueError as error:
        raise failure("protocol_error", str(error)) from error


def returned(value):
    return {"status": "returned", "value": value, "issued": [], "consumed": [],
            "capabilities_consumed": [], "choices_used": 0}
