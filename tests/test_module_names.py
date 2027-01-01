"""Catches names that a module uses but never imports or defines, without running its code."""

from __future__ import annotations

import builtins
import pathlib
import symtable
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
MODULE_NAMES = {"__file__", "__name__", "__doc__", "__spec__"}


def undefined_names(path: pathlib.Path) -> set[str]:
    top = symtable.symtable(path.read_text(encoding="utf-8"), str(path), "exec")
    known = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
    missing: set[str] = set()

    def walk(table: symtable.SymbolTable) -> None:
        for symbol in table.get_symbols():
            name = symbol.get_name()
            if symbol.is_global() and symbol.is_declared_global() and symbol.is_assigned():
                known.add(name)
            if symbol.is_referenced() and (symbol.is_global() or table is top):
                missing.add(name)
        for child in table.get_children():
            walk(child)

    walk(top)
    return missing - known - set(dir(builtins)) - MODULE_NAMES


class ModuleNameTests(unittest.TestCase):
    def test_no_module_uses_an_undefined_name(self) -> None:
        problems = {}
        for path in (ROOT / "app.py", *sorted((ROOT / "src").rglob("*.py"))):
            missing = undefined_names(path)
            if missing:
                problems[path.name] = sorted(missing)
        self.assertEqual(problems, {})


if __name__ == "__main__":
    unittest.main()
