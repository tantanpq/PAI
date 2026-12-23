#!/usr/bin/env python3
"""jcs.py — RFC 8785 JSON Canonicalization Scheme (JCS), stdlib only.

canonicalize(value) -> bytes (UTF-8) of the canonical form:

- objects: members sorted by their keys compared as arrays of UTF-16
  code units (RFC 8785 §3.2.3), no whitespace;
- strings: the minimal JSON escaping of RFC 8785 §3.2.2.2 — `"` and
  `\\` escaped, U+0000..U+001F as \\b \\t \\n \\f \\r or \\u00xx (lower
  case hex), everything else (including non-ASCII) emitted verbatim;
- numbers: the ECMAScript Number.prototype.toString serialization of
  the IEEE-754 double (RFC 8785 §3.2.2.3). Python ints are converted
  to doubles first (an int beyond 2**53 therefore serializes as its
  nearest double, exactly as a JavaScript JSON.stringify would); NaN
  and +/-Infinity are rejected;
- literals: true / false / null.

Input is the Python value model of the json module (dict with str
keys, list/tuple, str, int, float, bool, None). Anything else raises
JCSError.
"""


class JCSError(ValueError):
    pass


_SHORT_ESCAPES = {
    0x08: "\\b", 0x09: "\\t", 0x0A: "\\n", 0x0C: "\\f", 0x0D: "\\r",
    0x22: '\\"', 0x5C: "\\\\",
}


def _string(s):
    out = ['"']
    for ch in s:
        cp = ord(ch)
        esc = _SHORT_ESCAPES.get(cp)
        if esc is not None:
            out.append(esc)
        elif cp < 0x20:
            out.append("\\u%04x" % cp)
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _utf16_key(s):
    return s.encode("utf-16-be")


def number_to_string(x):
    """ECMAScript Number::toString(x) for a finite double."""
    if isinstance(x, bool):
        raise JCSError("bool is not a number")
    x = float(x)
    if x != x or x in (float("inf"), float("-inf")):
        raise JCSError("NaN/Infinity are not valid JSON numbers")
    if x == 0:
        return "0"  # also -0
    if x < 0:
        return "-" + number_to_string(-x)
    # repr() yields the shortest round-tripping decimal digits; recover
    # (digits, n) such that x = 0.d1d2...dk * 10**n.
    r = repr(x)
    if "e" in r or "E" in r:
        mant, exp = r.lower().split("e")
        exp = int(exp)
    else:
        mant, exp = r, 0
    if "." in mant:
        ip, fp = mant.split(".")
    else:
        ip, fp = mant, ""
    if fp == "0":
        fp = ""
    digits = (ip + fp).lstrip("0")
    # position of decimal point relative to the start of (ip + fp)
    lead_zeros = len(ip + fp) - len((ip + fp).lstrip("0"))
    n = len(ip) - lead_zeros + exp
    digits = digits.rstrip("0") or "0"
    k = len(digits)
    if k <= n <= 21:
        return digits + "0" * (n - k)
    if 0 < n <= 21:
        return digits[:n] + "." + digits[n:]
    if -6 < n <= 0:
        return "0." + "0" * (-n) + digits
    e = n - 1
    sign = "+" if e >= 0 else "-"
    if k == 1:
        return f"{digits}e{sign}{abs(e)}"
    return f"{digits[0]}.{digits[1:]}e{sign}{abs(e)}"


def _ser(v, out):
    if v is None:
        out.append("null")
    elif v is True:
        out.append("true")
    elif v is False:
        out.append("false")
    elif isinstance(v, str):
        out.append(_string(v))
    elif isinstance(v, (int, float)):
        out.append(number_to_string(v))
    elif isinstance(v, (list, tuple)):
        out.append("[")
        for i, item in enumerate(v):
            if i:
                out.append(",")
            _ser(item, out)
        out.append("]")
    elif isinstance(v, dict):
        for k in v:
            if not isinstance(k, str):
                raise JCSError(f"object key is not a string: {k!r}")
        out.append("{")
        for i, k in enumerate(sorted(v, key=_utf16_key)):
            if i:
                out.append(",")
            out.append(_string(k))
            out.append(":")
            _ser(v[k], out)
        out.append("}")
    else:
        raise JCSError(f"not a JSON value: {type(v).__name__}")


def canonicalize(value):
    """RFC 8785 canonical JSON of `value` as UTF-8 bytes."""
    out = []
    _ser(value, out)
    return "".join(out).encode("utf-8")


def canonical_str(value):
    return canonicalize(value).decode("utf-8")
