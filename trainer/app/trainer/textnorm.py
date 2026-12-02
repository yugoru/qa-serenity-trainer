"""Normalization and hashing of submissions.

Reference answers are stored only as salted hashes of normalized forms. The same
functions build the reference hashes and check submissions, so a submission is
credited when its normalized form is identical to a reference one.
"""

from __future__ import annotations

import hashlib
import re
from typing import Iterable

SALT = "serenity-2.9.1"
HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")

_TOKEN_RE = re.compile(r"[a-zа-я0-9]+")


def h(*parts: str) -> str:
    return hashlib.sha256((SALT + "|" + "|".join(parts)).encode("utf-8")).hexdigest()[:24]


# ---------- free text -------------------------------------------------------

def tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").lower().replace("ё", "е"))


def phrase_key(phrase: str) -> str:
    return h("ng", " ".join(tokens(phrase)))


def ngram_keys(text: str, n_max: int = 3) -> set[str]:
    toks = tokens(text)
    keys: set[str] = set()
    for n in range(1, n_max + 1):
        for i in range(len(toks) - n + 1):
            keys.add(h("ng", " ".join(toks[i : i + n])))
    return keys


# ---------- API paths -------------------------------------------------------

def _template_regex(template: str) -> re.Pattern[str]:
    parts = re.split(r"(\{[^}]+\})", template)
    rx = "".join("[^/]+" if p.startswith("{") else re.escape(p) for p in parts)
    return re.compile("^" + rx + "$")


class PathNormalizer:
    """Maps concrete paths (/orders/100001) to OpenAPI templates (/orders/{order_id})."""

    def __init__(self, templates: Iterable[str]) -> None:
        self.templates = sorted(set(templates), key=lambda t: (t.count("{"), -len(t)))
        self._rx = [(t, _template_regex(t)) for t in self.templates]

    def __call__(self, path: str) -> str:
        p = (path or "").strip()
        p = re.sub(r"^https?://[^/]+", "", p)
        p = p.split("?", 1)[0].split("#", 1)[0]
        p = re.sub(r"^/instances/[a-z0-9_]+(?=/)", "", p)
        if not p.startswith("/"):
            p = "/" + p
        if len(p) > 1:
            p = p.rstrip("/")
        if p in self.templates:
            return p
        for template, rx in self._rx:
            if rx.match(p):
                return template
        return p


def norm_method(method: str) -> str:
    return (method or "").strip().upper()


def norm_field(field: str | None) -> str:
    f = (field or "").strip().lower()
    f = re.sub(r"^\$\.?", "", f)
    f = re.sub(r"^(?:response|body|json|data)\.", "", f)
    f = re.sub(r"\[\d*\]", "", f)
    f = f.strip(". ")
    return f.rsplit(".", 1)[-1] if f else ""


_TYPE_ALIASES = {
    "number": "number", "integer": "number", "int": "number", "float": "number", "double": "number",
    "decimal": "number", "numeric": "number", "число": "number",
    "string": "string", "str": "string", "строка": "string", "text": "string",
    "boolean": "boolean", "bool": "boolean",
    "null": "null", "none": "null",
    "object": "object", "dict": "object", "array": "array", "list": "array",
}


def norm_type(value: str | None) -> str:
    v = (value or "").strip().lower().strip("\"'")
    return _TYPE_ALIASES.get(v, v)


def norm_status(value: str | int | None) -> str:
    m = re.search(r"\d{3}", str(value or ""))
    return m.group() if m else ""


def contract_key(kind: str, method: str, path: str, field: str | None, expected, actual,
                 paths: PathNormalizer) -> str:
    kind = (kind or "").strip().lower()
    m, p = norm_method(method), paths(path)
    if kind == "type":
        return h("contract", kind, m, p, norm_field(field), norm_type(expected), norm_type(actual))
    if kind == "extra_field":
        return h("contract", kind, m, p, norm_field(field))
    if kind == "status_code":
        return h("contract", kind, m, p, norm_status(expected), norm_status(actual))
    return h("contract", "unknown", kind)


# ---------- artifacts -------------------------------------------------------

def norm_artifact(raw: str, paths: PathNormalizer) -> str:
    s = (raw or "").strip()
    m = re.fullmatch(r"(?i)(BR|SHOP)\s*-\s*(\d+)", s)
    if m:
        return f"{m.group(1).upper()}-{int(m.group(2))}"
    low = s.lower()
    if low.startswith("openapi:"):
        rest = s.split(":", 1)[1].strip()
        parts = rest.split(None, 1)
        if len(parts) == 2 and parts[0].upper() in HTTP_METHODS:
            return f"openapi:{parts[0].upper()} {paths(parts[1])}"
        return "openapi:" + rest
    if low.startswith("confluence:"):
        name = low.split(":", 1)[1].strip()
        name = re.sub(r"\.html?$", "", name.rsplit("/", 1)[-1])
        return "confluence:" + name
    return s


def pair_key(a: str, b: str, paths: PathNormalizer) -> str:
    x, y = sorted((norm_artifact(a, paths), norm_artifact(b, paths)))
    return h("req", x, y)


# ---------- triage ----------------------------------------------------------

def triage_label_key(test: str, category: str) -> str:
    return h("triage", (test or "").strip(), (category or "").strip().lower())


def triage_test_key(test: str) -> str:
    return h("triage-test", (test or "").strip())


def triage_pair_key(a: str, b: str) -> str:
    x, y = sorted(((a or "").strip(), (b or "").strip()))
    return h("triage-pair", x, y)


# ---------- obfuscated case metadata ----------------------------------------

def _stream(key: str, n: int) -> bytes:
    out = b""
    i = 0
    while len(out) < n:
        out += hashlib.sha256(f"{SALT}|case|{key}|{i}".encode()).digest()
        i += 1
    return out[:n]


def seal(key: str, text: str) -> str:
    import base64

    raw = text.encode("utf-8")
    return base64.b64encode(bytes(a ^ b for a, b in zip(raw, _stream(key, len(raw))))).decode()


def unseal(key: str, blob: str) -> str:
    import base64

    raw = base64.b64decode(blob)
    return bytes(a ^ b for a, b in zip(raw, _stream(key, len(raw)))).decode("utf-8")
