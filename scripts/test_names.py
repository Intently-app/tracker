"""Every name a script uses exists. Compiling doesn't tell: migrate_project.py called a function that an edit had
removed (tracker#439), and it was found in the middle of a move (tracker#416)."""
import ast
import builtins
import pathlib
import symtable
import unittest

SCRIPTS = sorted((pathlib.Path(__file__).parent).glob("*.py"))


def undefined(source, name="<script>"):
    top = symtable.symtable(source, name, "exec")
    known = set(dir(builtins)) | {"__file__", "__name__", "__doc__"} | {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported()}
    for node in ast.walk(ast.parse(source)):  # `global x` inside a function defines x for the module
        if isinstance(node, ast.Global):
            known |= set(node.names)
    out, todo = set(), [top]
    while todo:
        t = todo.pop()
        todo += t.get_children()
        out |= {s.get_name() for s in t.get_symbols() if s.is_referenced() and s.is_global() and s.get_name() not in known}
    return sorted(out)


class Names(unittest.TestCase):
    def test_every_script(self):
        self.assertGreater(len(SCRIPTS), 3)
        for p in SCRIPTS:
            with self.subTest(p.name):
                self.assertEqual(undefined(p.read_text(), p.name), [])

    def test_it_can_tell(self):
        self.assertEqual(undefined("import os\ndef a():\n    return gone(os, len)\n"), ["gone"])


if __name__ == "__main__":
    unittest.main()
