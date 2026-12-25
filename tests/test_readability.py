"""Keep first-party Python readable without importing the GUI or the guest."""

import ast
from pathlib import Path
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]
SOURCE_FOLDERS = ("guest", "studio", "tests", "tools")

# These names are entry points or fields defined outside this repository.
EXTERNAL_NAMES = {
    "guest/bluetooth_808.py": {"_close_dev", "from_guest"},
    "guest/studio_bluetooth.py": {"inquiry_token", "inquiry_mode"},
    "studio/bt_windows.py": {"_fields_"},
    "studio/updates.py": {"redirect_request"},
    "studio/wap.py": {"handle_starttag", "handle_endtag", "handle_data"},
    "tests/test_camera.py": {"id"},  # QCameraDevice test double
}
TEST_API_NAMES = {"return_value", "side_effect", "external_attr", "inquiry_mode"}


def sourceFiles():
    yield from ROOT.glob("*.py")
    for folder in SOURCE_FOLDERS:
        yield from (ROOT / folder).rglob("*.py")


def declaredName(node):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return node.name
    if isinstance(node, ast.arg):
        return node.arg
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
        return node.id
    if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
        return node.attr
    if isinstance(node, ast.ExceptHandler):
        return node.name
    if isinstance(node, ast.alias):
        return node.asname
    return None


def checkName(name, exceptions):
    if not name or name == "_" or name in exceptions:
        return None
    if name.startswith("__") and name.endswith("__"):
        return None
    identifier = name.lstrip("_")
    if len(identifier) < 3:
        return f"Use a descriptive name for {name!r}"
    if "_" in identifier and not identifier.isupper():
        return f"Use camelCase for {name!r}"
    return None


def checkSource(path):
    relativePath = path.relative_to(ROOT).as_posix()
    exceptions = EXTERNAL_NAMES.get(relativePath, set())
    if relativePath.startswith("tests/"):
        exceptions = exceptions | TEST_API_NAMES
    tree = ast.parse(path.read_bytes(), filename=relativePath)
    for node in ast.walk(tree):
        problem = checkName(declaredName(node), exceptions)
        if isinstance(node, (ast.Lambda, ast.AugAssign, ast.NamedExpr, ast.IfExp)):
            problem = "Expand the expression into explicit statements"
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.If, ast.For, ast.While)):
            if node.lineno == node.body[0].lineno:
                problem = "Put the body on a separate line"
        if problem:
            yield f"{relativePath}:{node.lineno} {problem}"


class ReadabilityTests(TestCase):
    def testFirstPartySources(self):
        issues = []
        for path in sorted(sourceFiles()):
            issues.extend(checkSource(path))
        self.assertFalse(issues, "\n".join(issues))
