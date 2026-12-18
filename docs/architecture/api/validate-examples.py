"""Documentation fixtures only. Run with PyYAML, jsonschema and openapi-spec-validator installed."""
import json
import re
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from openapi_spec_validator import validate

base = Path(__file__).resolve().parent
doc = yaml.safe_load((base / "openapi.yaml").read_text())
validate(doc)
cases = json.loads((base / "api-example-fixtures.json").read_text())
operations = {
    op["operationId"]: (path, method.upper(), op)
    for path, methods in doc["paths"].items()
    for method, op in methods.items()
}
assert len(operations) == sum(len(methods) for methods in doc["paths"].values())

def resolve(item):
    while "$ref" in item:
        value = doc
        for key in item["$ref"].removeprefix("#/").split("/"):
            value = value[key]
        item = value
    return item

def check(value, schema):
    # Bundle the schema components in the validation root so local refs resolve.
    Draft202012Validator(
        {**schema, "components": doc["components"]},
        format_checker=FormatChecker(),
    ).validate(value)

for case in cases:
    template, method, op = operations[case["operation_id"]]
    assert method == case["method"]
    matches = re.fullmatch(re.sub(r"\{([^}]+)\}", r"(?P<\1>[^/]+)", template), case["path"])
    assert matches, case["path"]
    path_values = matches.groupdict()
    loc = {"path": path_values, "header": case["headers"], "query": case["query"]}
    for p in op.get("parameters", []):
        prm = resolve(p)
        supplied = loc[prm["in"]]
        if prm["required"]:
            assert prm["name"] in supplied, (case["title"], prm["name"])
        if prm["name"] in supplied:
            check(supplied[prm["name"]], prm["schema"])
    # Check illustrative auth/CSRF credentials for successful fixtures; this
    # only checks presence, not cryptographic validity or actual enforcement.
    if case["status"] < 400:
        def has_scheme(name):
            scheme = doc["components"]["securitySchemes"][name]
            location = case.get("cookies", {}) if scheme["in"] == "cookie" else case["headers"]
            return bool(location.get(scheme["name"]))
        alternatives = op.get("security", [])
        if alternatives:
            assert any(all(has_scheme(name) for name in option) for option in alternatives), case["title"]
    if "requestBody" in op:
        check(case["request"], op["requestBody"]["content"]["application/json"]["schema"])
    else:
        assert case["request"] is None
    response = resolve(op["responses"][str(case["status"])])
    if "content" in response:
        check(case["response"], response["content"]["application/json"]["schema"])
    else:
        assert case["response"] is None
    print("PASS", case["title"])
print(f"{len(operations)} unique operations, {len(doc['components']['schemas'])} schemas, {len(cases)} example cases validated.")
print("Shape and specification validation only; application and semantic behavior not executed.")
