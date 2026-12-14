"""The MCP tools import what they use inside the function, so a wrong name only shows when the tool is called
on a mirror (set_module_permissions imported mirrordash_core.events, which never existed). This imports each
one ahead of that."""

import ast
import importlib
from pathlib import Path

import pytest

MCP = Path(__file__).parents[1] / "mirrordash_core/features/mcp"
LOCAL_IMPORTS = sorted({(node.module, alias.name)
                        for file in MCP.glob("*.py")
                        for node in ast.walk(ast.parse(file.read_text()))
                        if isinstance(node, ast.ImportFrom) and node.col_offset and node.module
                        and node.module.startswith("mirrordash_core")
                        for alias in node.names})


@pytest.mark.parametrize("module, name", LOCAL_IMPORTS)
def test_the_mcp_tools_import_what_exists(module, name):
    imported = importlib.import_module(module)
    assert hasattr(imported, name) or importlib.util.find_spec(f"{module}.{name}"), f"{module} has no {name}"
