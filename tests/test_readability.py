"""Keep first-party Python readable without importing the GUI or the guest."""

import ast
import tokenize
from io import BytesIO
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
    "tests/test_rom_patches.py": {"device_id"},  # Qembian instance API test double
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


def checkLayout(source, relativePath):
    # INDENT tokens represent real block boundaries, excluding wrapped
    # arguments, comments and embedded text such as help or guest scripts.
    blockDepth = 0
    for token in tokenize.tokenize(BytesIO(source).readline):
        if token.type == tokenize.INDENT:
            blockDepth = blockDepth + 1
            if token.string != "    " * blockDepth:
                yield f"{relativePath}:{token.start[0]} Use four spaces per block"
        elif token.type == tokenize.DEDENT:
            blockDepth = blockDepth - 1
        elif token.type == tokenize.OP and token.string == ";":
            yield f"{relativePath}:{token.start[0]} Put each statement on its own line"


def checkSource(path):
    relativePath = path.relative_to(ROOT).as_posix()
    exceptions = EXTERNAL_NAMES.get(relativePath, set())
    if relativePath.startswith("tests/"):
        exceptions = exceptions | TEST_API_NAMES
    source = path.read_bytes()
    tree = ast.parse(source, filename=relativePath)
    yield from checkLayout(source, relativePath)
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
    def testBlockLayoutIgnoresWrappedCallsAndText(self):
        source = b"if ready:\n    report(\n        'first; second',\n    )\n"
        self.assertEqual(list(checkLayout(source, "example.py")), [])

    def testRejectCompressedLayout(self):
        source = b"if ready:\n  start(); finish()\n"
        problems = list(checkLayout(source, "example.py"))
        self.assertEqual(len(problems), 2)
        self.assertIn("four spaces", problems[0])
        self.assertIn("own line", problems[1])

    def testFirstPartySources(self):
        issues = []
        for path in sorted(sourceFiles()):
            issues.extend(checkSource(path))
        self.assertFalse(issues, "\n".join(issues))
