"""Check owned Python sources and the bounded list of historical exceptions."""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCOPES = ("core", "ui", "plugin_src", "integrations", "tools", "tests")
LIMIT = 600


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate exception or field: {key}")
        result[key] = value
    return result


def source_sizes(root):
    paths = list(root.glob("*.py"))
    for scope in SCOPES:
        paths.extend((root / scope).rglob("*.py"))
    return {
        path.relative_to(root).as_posix(): len(path.read_text(encoding="utf-8-sig").splitlines())
        for path in sorted(paths)
        if "__pycache__" not in path.relative_to(root).parts
    }


def check(sizes, exceptions):
    if not isinstance(exceptions, dict):
        return ["expected an object keyed by relative file paths"]
    errors = []
    for path, rule in exceptions.items():
        if path not in sizes:
            errors.append(f"{path}: exception path missing or outside checked sources")
        elif sizes[path] <= LIMIT:
            errors.append(f"{path}: remove obsolete exception ({sizes[path]} <= {LIMIT})")
        if not isinstance(rule, dict):
            errors.append(f"{path}: expected an exception object")
            continue
        for field in ("reason", "split_plan"):
            if not isinstance(rule.get(field), str) or not rule[field].strip():
                errors.append(f"{path}: missing {field}")
        cap = rule.get("max_lines")
        if type(cap) is not int or cap <= LIMIT:
            errors.append(f"{path}: max_lines must be an integer above {LIMIT}")
        elif sizes.get(path, 0) > cap:
            errors.append(f"{path}: {sizes[path]} lines exceeds registered maximum of {cap}")
    for path, lines in sizes.items():
        if lines > LIMIT and path not in exceptions:
            errors.append(f"{path}: {lines} lines exceeds {LIMIT} without a documented exception")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", action="store_true", help="show largest sources and registered limits")
    args = parser.parse_args()
    try:
        sizes = source_sizes(ROOT)
        rules = (ROOT / "docs/FILE_SIZE_EXCEPTIONS.json").read_text(encoding="utf-8-sig")
        exceptions = json.loads(rules, object_pairs_hook=unique_fields)
        errors = check(sizes, exceptions)
    except (OSError, ValueError) as exc:
        print(f"Cannot check source sizes: {exc}")
        return 1
    if errors:
        print("\n".join(errors))
        return 1
    if args.report:
        for path, lines in sorted(sizes.items(), key=lambda pair: -pair[1]):
            if lines >= LIMIT * 0.9:
                cap = exceptions.get(path, {}).get("max_lines", LIMIT)
                print(f"{lines:4}/{cap:4}  {path}")
    print(f"PASS: {len(sizes)} Python files checked; limit {LIMIT}; {len(exceptions)} documented exceptions.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
