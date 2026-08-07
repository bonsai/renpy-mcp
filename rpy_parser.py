"""Ren'Py (.rpy) ファイルパーサー。

pure Python のみで .rpy から以下の要素を抽出する。
- label / screen / transform / image
- define / default による Character 定義
- 検証に使う基本チェック
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field


@dataclass
class RpyElement:
    """.rpy 内の名前付き要素"""

    kind: str            # label / screen / transform / image / character / variable
    name: str
    file: str
    line: int
    source: str = ""


@dataclass
class RpyFile:
    """1 つの .rpy ファイルの解析結果"""

    path: str
    elements: list[RpyElement] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)


_LABEL_RE = re.compile(r"^\s*label\s+([A-Za-z_][\w.]*)\s*(?:\(.*\))?\s*:")
_SCREEN_RE = re.compile(r"^\s*screen\s+([A-Za-z_]\w*)\s*(?:\(.*\))?\s*:")
_TRANSFORM_RE = re.compile(r"^\s*transform\s+([A-Za-z_]\w*)\s*(?:\(.*\))?\s*:")
_IMAGE_RE = re.compile(r"^\s*image\s+([A-Za-z_][\w.\s-]*?)\s*=\s*")
_DEFINE_RE = re.compile(r"^\s*(?:define|default)\s+([A-Za-z_]\w*)\s*=")
_CHARACTER_RE = re.compile(
    r"^\s*(?:define|default)\s+([A-Za-z_]\w*)\s*=\s*Character\("
)
_PYTHON_RE = re.compile(r"^\s*(?:init|python|screen|transform|label|menu)\s+")
_TRIPLE = ('"""', "'''")


def _strip_strings(line: str) -> str:
    """行内の文字列リテラルを空白に置換（パース用）"""
    out = []
    i = 0
    in_str = False
    quote = ""
    while i < len(line):
        ch = line[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                in_str = False
            i += 1
            continue
        if ch in ("'", '"'):
            in_str = True
            quote = ch
            out.append(" ")
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _parse_file(path: str) -> RpyFile:
    """1 ファイルを解析する。文字列の文脈外にあるキーワードのみ拾う。"""
    result = RpyFile(path=path)

    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except (OSError, UnicodeDecodeError) as e:
        result.issues.append(f"read error: {e}")
        return result

    in_triple = False
    triple_q = ""

    for lineno, raw in enumerate(lines, 1):
        stripped = _strip_strings(raw)

        # triple-quoted 文字列の追跡
        for tq in _TRIPLE:
            if in_triple:
                if tq in raw:
                    in_triple = False
                break
            if tq in raw:
                in_triple = True
                triple_q = tq
                break

        code = stripped.strip()
        if not code or code.startswith("#"):
            continue

        for name_re, kind in (
            (_CHARACTER_RE, "character"),
            (_DEFINE_RE, "variable"),
            (_LABEL_RE, "label"),
            (_SCREEN_RE, "screen"),
            (_TRANSFORM_RE, "transform"),
            (_IMAGE_RE, "image"),
        ):
            m = name_re.match(stripped)
            if m:
                name = m.group(1).strip().split()[0] if kind == "image" else m.group(1)
                result.elements.append(
                    RpyElement(kind=kind, name=name, file=path, line=lineno, source=code)
                )
                break

        # 基本チェック: 閉じていない括弧/クォート（簡易）
        if code.count("(") != code.count(")") and not code.startswith("#"):
            if not code.endswith(":") or "def " in code or "class " in code:
                result.issues.append(f"L{lineno}: 括弧の不整合 '{code[:40]}'")

    return result


def parse_project(game_dir: str) -> list[RpyFile]:
    """game/ 配下の全 .rpy を解析"""
    game_dir = os.path.abspath(game_dir)
    if not os.path.isdir(game_dir):
        return []
    files = []
    for root, _dirs, fnames in os.walk(game_dir):
        for fn in sorted(fnames):
            if fn.endswith(".rpy"):
                files.append(os.path.join(root, fn))
    return [_parse_file(f) for f in sorted(files)]


def project_summary(game_dir: str) -> dict:
    """プロジェクト全体の要約 JSON"""
    parsed = parse_project(game_dir)
    by_kind: dict[str, list[dict]] = {}
    issues: list[str] = []
    files = []
    for rf in parsed:
        files.append(os.path.relpath(rf.path, os.path.dirname(game_dir)))
        issues.extend(rf.issues)
        for el in rf.elements:
            by_kind.setdefault(el.kind, []).append(
                {"name": el.name, "file": os.path.relpath(el.file, os.path.dirname(game_dir)), "line": el.line}
            )
    return {"files": files, "elements": by_kind, "issues": issues}


def find_element(game_dir: str, kind: str, name: str) -> RpyElement | None:
    for rf in parse_project(game_dir):
        for el in rf.elements:
            if el.kind == kind and el.name == name:
                return el
    return None


if __name__ == "__main__":
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else "."
    print(json.dumps(project_summary(target), ensure_ascii=False, indent=2))
