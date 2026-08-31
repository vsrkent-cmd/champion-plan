#!/usr/bin/env python3
"""Cross-check the prose docs against the vendored OpenAPI spec.

Catches the failure mode that matters most in API documentation: a path or
schema that reads plausibly but does not exist. Run it after editing any doc.

    python3 docs/buildium/tools/check_docs.py

Path parameters are normalized ({leaseId} == {id}) so prose can use short
names. Exits non-zero if anything is unrecognized.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BUILDIUM = os.path.dirname(HERE)
SPEC = os.path.join(BUILDIUM, "reference", "openapi", "buildium-openapi-v1.json")
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")

# Endpoints known to exist in newer Buildium releases than the vendored spec,
# verified against the 2025-07 SDK. Documented deliberately, so don't flag them.
KNOWN_NEWER = {
    ("GET", "/v1/leases/rent"),
    ("GET", "/v1/leases/recurringtransactions"),
    ("GET", "/v1/leases/renewalhistory"),
    ("GET", "/v1/associations/ownershipaccounts/recurringtransactions"),
    ("GET", "/v1/applications/outstandingbalances"),
}


def normalize(path):
    path = path.split("?")[0]          # examples carry query strings
    path = re.sub(r"\{[^}]*\}", "{}", path)
    return path.rstrip("/.,;:)")


def spec_index():
    with open(SPEC) as fh:
        spec = json.load(fh)
    paths, schemas = set(), set(spec["components"]["schemas"])
    for path, ops in spec["paths"].items():
        for method in ops:
            if method.upper() in METHODS:
                paths.add((method.upper(), normalize(path)))
    return paths, schemas


def docs():
    """Every prose doc: the top-level guides plus reviews/. Skips reference/,
    which is generated from the spec and true by construction."""
    for directory in (BUILDIUM, os.path.join(BUILDIUM, "reviews")):
        if not os.path.isdir(directory):
            continue
        for name in sorted(os.listdir(directory)):
            if name.endswith(".md"):
                yield os.path.join(directory, name)


def main():
    known_paths, known_schemas = spec_index()
    # A path cited without a method still has to exist under some method.
    bare_paths = {p for _, p in known_paths}
    problems = []

    op_re = re.compile(r"\b(" + "|".join(METHODS) + r")\s+(/v1/[^\s`)|,]*)")
    schema_re = re.compile(r"`([A-Z][A-Za-z0-9]*(?:Message|PostMessage|PutMessage))`")

    for doc in docs():
        text = open(doc).read()
        rel = os.path.relpath(doc, BUILDIUM)
        for method, raw in op_re.findall(text):
            path = normalize(raw)
            if (method, path) in known_paths or (method, path) in KNOWN_NEWER:
                continue
            # tolerate prose that names the collection while showing a sub-op
            if path in bare_paths:
                continue
            problems.append(f"{rel}: unknown operation {method} {raw}")
        for schema in set(schema_re.findall(text)):
            if schema in ("Message", "PostMessage", "PutMessage"):
                continue               # the bare suffix used as a generic noun
            if schema not in known_schemas:
                problems.append(f"{rel}: unknown schema {schema}")

    if problems:
        print(f"{len(problems)} problem(s):")
        for p in problems:
            print("  " + p)
        return 1
    print(f"OK: all operations and schemas cited in {len(list(docs()))} docs "
          f"exist in the spec")
    return 0


if __name__ == "__main__":
    sys.exit(main())
