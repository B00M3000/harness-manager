"""Every command that hm's own messages tell you to run exists."""
import ast
import re
import unittest
from pathlib import Path

from hmlib import cli

FOLDER = Path(cli.__file__).resolve().parent
# "run: hm setup", "Run hm setup", "hm down app, then hm up app". Not "hm does ...", which is about hm.
ADVICE = re.compile(r"(?:[:;,(] ?|\b(?:run|with|or|and|then|see|use|try|does|like|in) )hm (?:update --undo\b|([a-z]+)\b)", re.I)
ABOUT_HM = {"does", "cannot", "can", "keeps", "makes", "names", "says", "starts", "could", "is", "was", "did", "puts", "gets", "asks", "uses", "adds", "needs", "as"}


def texts(file):
    """The strings in a module, with ... for what is filled in. Without the descriptions of functions."""
    tree = ast.parse(file.read_text())
    inner = {id(part) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for part in node.values}
    docs = {id(node.body[0].value) for node in ast.walk(tree) if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and node.body and isinstance(node.body[0], ast.Expr)}
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            yield "".join(part.value if isinstance(part, ast.Constant) else "..." for part in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in inner | docs:
            yield node.value


class Words(unittest.TestCase):
    def test_commands_in_messages(self):
        commands = next(a for a in cli.parser()._actions if a.dest == "command").choices
        found = {(m[1], file.name) for file in FOLDER.glob("*.py") for text in texts(file) for m in ADVICE.finditer(text) if m[1]}
        self.assertGreater(len(found), 30)
        self.assertEqual({(word, file) for word, file in found if word not in commands and word not in ABOUT_HM}, set())
