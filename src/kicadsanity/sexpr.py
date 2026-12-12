"""Lossless KiCad s-expression parser and targeted editor.

Every token keeps the whitespace that preceded it, so ``dumps(parse(text)) == text``
byte for byte. Edits are small splices into that tree, which keeps git diffs minimal
and leaves content KiCadSanity does not understand untouched.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

# One token per match: leading whitespace, then one of
#   ( | ) | "quoted string" | |embedded data block| | bare atom
_TOKEN = re.compile(
    r"""(?P<ws>\s*)
        (?:(?P<open>\()
          |(?P<close>\))
          |(?P<str>"(?:\\.|[^"\\])*")
          |(?P<data>\|[^|]*\|)
          |(?P<atom>[^\s()"]+)
        )""",
    re.VERBOSE | re.DOTALL,
)

_UNESCAPE = re.compile(r"\\(.)", re.DOTALL)
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t"}


class SexprError(ValueError):
    pass


class Atom:
    """A leaf token. ``raw`` is exactly as written (including quotes)."""

    __slots__ = ("ws", "raw")

    def __init__(self, raw: str, ws: str = " "):
        self.ws = ws
        self.raw = raw

    @property
    def quoted(self) -> bool:
        return self.raw.startswith('"')

    @property
    def value(self) -> str:
        if self.quoted:
            return _UNESCAPE.sub(lambda m: _ESCAPES.get(m.group(1), m.group(1)), self.raw[1:-1])
        return self.raw

    def set_value(self, value: str, quoted: bool | None = None) -> None:
        if quoted is None:
            quoted = self.quoted
        self.raw = quote(value) if quoted else value

    def __repr__(self) -> str:
        return f"Atom({self.raw})"


class SList:
    """A parenthesised list. ``close_ws`` is the whitespace before the ``)``."""

    __slots__ = ("ws", "items", "close_ws")

    def __init__(self, items: list[Atom | SList] | None = None, ws: str = "", close_ws: str = ""):
        self.ws = ws
        self.items = items if items is not None else []
        self.close_ws = close_ws

    # -- reading ---------------------------------------------------------------

    @property
    def head(self) -> str | None:
        """The list's keyword, e.g. ``footprint`` for ``(footprint "X" ...)``."""
        if self.items and isinstance(self.items[0], Atom):
            return self.items[0].raw
        return None

    def atoms(self) -> list[str]:
        """Values of the direct atom children after the head."""
        return [i.value for i in self.items[1:] if isinstance(i, Atom)]

    def arg(self, index: int = 0, default: str | None = None) -> str | None:
        """Value of the ``index``-th item after the head, if it is an atom."""
        pos = index + 1
        if pos < len(self.items) and isinstance(self.items[pos], Atom):
            return self.items[pos].value
        return default

    def lists(self) -> Iterator[SList]:
        return (i for i in self.items if isinstance(i, SList))

    def find_all(self, head: str) -> list[SList]:
        return [i for i in self.items if isinstance(i, SList) and i.head == head]

    def find(self, head: str) -> SList | None:
        for i in self.items:
            if isinstance(i, SList) and i.head == head:
                return i
        return None

    def get(self, head: str, default: str | None = None) -> str | None:
        """First argument of the child list ``head``: ``(layer "F.Cu")`` -> ``F.Cu``."""
        child = self.find(head)
        return child.arg(0, default) if child is not None else default

    def prop_node(self, name: str) -> SList | None:
        for p in self.find_all("property"):
            if p.arg(0) == name:
                return p
        return None

    def prop(self, name: str, default: str | None = None) -> str | None:
        node = self.prop_node(name)
        return node.arg(1, default) if node is not None else default

    def walk(self) -> Iterator[SList]:
        """This list and every list beneath it, depth first."""
        stack = [self]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(reversed([i for i in node.items if isinstance(i, SList)]))

    # -- editing ---------------------------------------------------------------

    def child_indent(self) -> str:
        """Whitespace that precedes this list's child lists (newline + indent)."""
        for i in self.items:
            if isinstance(i, SList) and "\n" in i.ws:
                idx = i.ws.rfind("\n")
                start = idx - 1 if idx > 0 and i.ws[idx - 1] == "\r" else idx
                return i.ws[start:]
        newline = "\r\n" if "\r\n" in self.ws or "\r\n" in self.close_ws else "\n"
        own = self.ws.rsplit("\n", 1)[-1] if "\n" in self.ws else ""
        return newline + own + "\t"

    def insert_after(self, new: SList, after: SList | Atom | None = None) -> SList:
        """Insert ``new`` after ``after`` (or at the end), indented like its siblings."""
        new.ws = self.child_indent()
        if "\n" not in self.close_ws:
            # single-line list becoming multi-line: put ")" on its own line
            indent = new.ws[:-1] if new.ws.endswith("\t") else new.ws
            self.close_ws = indent
        index = len(self.items) if after is None else self.items.index(after) + 1
        self.items.insert(index, new)
        return new

    def remove(self, child: SList | Atom) -> None:
        self.items.remove(child)

    def set_arg(self, index: int, value: str, quoted: bool | None = None) -> None:
        item = self.items[index + 1]
        if not isinstance(item, Atom):
            raise SexprError(f"argument {index} of ({self.head} ...) is not an atom")
        item.set_value(value, quoted)

    def set_prop(self, name: str, value: str) -> bool:
        """Set an existing property's value. Returns False if there is no such property."""
        node = self.prop_node(name)
        if node is None:
            return False
        node.set_arg(1, value, quoted=True)
        return True

    def dumps(self) -> str:
        """This list as text, without the whitespace that precedes it."""
        out: list[str] = []
        _write(self, out)
        return "".join(out)[len(self.ws) :]

    def clone(self) -> SList:
        return parse(self.dumps()).root

    def relayout(self, depth: int, newline: str) -> SList:
        """Re-indent (tabs) so this list sits at ``depth``, using ``newline`` line endings.

        Used when a node moves between files, e.g. a symbol embedded in a schematic
        (depth 2, LF) into a library file (depth 1, maybe CRLF).
        """
        current = None

        def fix(ws: str, shift: int) -> str:
            if "\n" not in ws:
                return ws
            lines = ws.replace("\r\n", "\n").split("\n")
            tabs = max(0, len(lines[-1].replace("    ", "\t")) + shift)
            return newline * (len(lines) - 1) + "\t" * tabs

        # the node's own indentation is the reference point
        own = self.ws.replace("\r\n", "\n").split("\n")[-1] if "\n" in self.ws else ""
        current = len(own.replace("    ", "\t"))
        if "\n" not in self.ws:  # unknown: infer from the closing parenthesis
            closing = self.close_ws.replace("\r\n", "\n").split("\n")[-1]
            current = len(closing.replace("    ", "\t")) if "\n" in self.close_ws else depth
        shift = depth - current
        for node in self.walk():
            node.ws = fix(node.ws, shift)
            node.close_ws = fix(node.close_ws, shift)
            for item in node.items:
                if isinstance(item, Atom):
                    item.ws = fix(item.ws, shift)
        if "\n" not in self.ws:
            self.ws = newline + "\t" * depth
        return self

    def __repr__(self) -> str:
        return f"SList({self.head}, {len(self.items)} items)"


class Document:
    """A parsed file: optional BOM, the root list, and anything after it."""

    __slots__ = ("bom", "root", "tail")

    def __init__(self, root: SList, tail: str = "", bom: str = ""):
        self.root = root
        self.tail = tail
        self.bom = bom

    def dumps(self) -> str:
        out: list[str] = [self.bom]
        _write(self.root, out)
        out.append(self.tail)
        return "".join(out)


def quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def build(head: str, *args: str | SList, quoted: bool = True) -> SList:
    """Build a simple single-line list, e.g. ``build("path", "/abc")`` -> ``(path "/abc")``."""
    items: list[Atom | SList] = [Atom(head, ws="")]
    for a in args:
        if isinstance(a, SList):
            a.ws = " "
            items.append(a)
        else:
            items.append(Atom(quote(a) if quoted else a, ws=" "))
    return SList(items)


def parse(text: str) -> Document:
    bom = ""
    if text.startswith("\ufeff"):
        bom, text = "\ufeff", text[1:]
    root: SList | None = None
    stack: list[SList] = []
    pos = 0
    end = len(text)
    match = _TOKEN.match
    while pos < end:
        m = match(text, pos)
        if m is None:
            if text[pos:].strip() == "":
                break
            raise SexprError(f"unexpected character at offset {pos}: {text[pos : pos + 20]!r}")
        kind = m.lastgroup
        ws = m.group("ws")
        if kind == "open":
            node = SList(ws=ws)
            if stack:
                stack[-1].items.append(node)
            elif root is None:
                root = node
            else:
                raise SexprError(f"second top-level list at offset {m.start()}")
            stack.append(node)
        elif kind == "close":
            if not stack:
                raise SexprError(f"unbalanced ')' at offset {m.start()}")
            stack.pop().close_ws = ws
            if not stack:
                pos = m.end()
                break
        else:
            if not stack:
                raise SexprError(f"atom outside any list at offset {m.start()}")
            stack[-1].items.append(Atom(m.group(kind), ws))
        pos = m.end()
    if stack or root is None:
        raise SexprError("unexpected end of file (unbalanced parentheses)")
    if text[pos:].strip():
        raise SexprError(f"unexpected content after the top-level list at offset {pos}")
    return Document(root, tail=text[pos:], bom=bom)


def _write(node: SList, out: list[str]) -> None:
    # iterative to cope with deeply nested files without hitting the recursion limit
    stack: list[object] = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, Atom):
            out.append(item.ws)
            out.append(item.raw)
        else:
            assert isinstance(item, SList)
            out.append(item.ws)
            out.append("(")
            stack.append(item.close_ws + ")")
            stack.extend(reversed(item.items))


def load(path: str | Path) -> Document:
    """Read a KiCad file without newline translation so it round-trips exactly."""
    with open(path, encoding="utf-8", newline="") as f:
        return parse(f.read())


def save(doc: Document, path: str | Path) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(doc.dumps())
