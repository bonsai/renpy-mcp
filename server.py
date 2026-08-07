"""Ren'Py MCP Server

Ren'Py プロジェクトを AI アシスタントから操作するための MCP サーバー。

Tools:
- renpy_create_project : 新規プロジェクトを作成
- renpy_list_labels    : ラベル一覧
- renpy_list_characters: キャラクター定義一覧
- renpy_list_screens   : スクリーン一覧
- renpy_add_label      : ラベルを追加
- renpy_add_character  : キャラクターを追加
- renpy_validate       : .rpy 構文チェック
- renpy_summary        : プロジェクト概要
- renpy_run            : Ren'Py SDK でゲームを起動
- renpy_sdk_path       : SDK パスの確認
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

from rpy_parser import parse_project, project_summary, find_element

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:  # mcp 1.x fallback
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore

SERVER_NAME = "renpy-mcp"
VERSION = "0.1.0"

DEFAULT_SDK_HINTS = [
    os.environ.get("RENPY_SDK", ""),
    os.path.expanduser("~/renpy-*-sdk"),
]


def _resolve_sdk(sdk_path: str | None) -> str | None:
    """SDK ディレクトリを解決する。未指定なら HOME 配下を探す。"""
    candidates = []
    if sdk_path:
        candidates.append(os.path.expanduser(sdk_path))
    candidates.extend(
        os.path.expanduser(p) for p in DEFAULT_SDK_HINTS if p and "*" not in p
    )
    home = os.path.expanduser("~")
    if os.path.isdir(home):
        for entry in sorted(os.listdir(home), reverse=True):
            if entry.startswith("renpy-") and entry.endswith("-sdk"):
                candidates.append(os.path.join(home, entry))

    for c in candidates:
        if c and os.path.isfile(os.path.join(c, "renpy.py")):
            return c
    return None


def _find_game_dir(project_path: str) -> str:
    """プロジェクトの game ディレクトリを探す"""
    p = os.path.abspath(os.path.expanduser(project_path))
    game = os.path.join(p, "game")
    return game if os.path.isdir(game) else p


PROJECT_TEMPLATE = """\
﻿define config.name = "{name}"
define config.version = "0.1"

define gui.show_name = True

define config.save_directory = "{save_dir}"

define config.has_autosave = False
define config.has_quicksave = False

define config.has_voice = False
define config.has_music = False
define config.has_sound = False
"""

GUI_TEMPLATE = """\
﻿define gui.text_color = "#ffffff"
define gui.text_size = 24
define gui.text_font = "DejaVuSans.ttf"

define gui.dialogue_xpos = 80
define gui.dialogue_ypos = 60
define gui.dialogue_width = 900
define gui.dialogue_height = 200

define gui.choice_button_width = 800

default narrator = Character(what_color="#cccccc", what_size=24)
"""

SCRIPT_TEMPLATE = """\
﻿define e = Character("エイリーン", color="#c8ffc8")

label start:

    scene bg room

    "Ren'Py プロジェクト「{name}」の始まりです。"

    e "Hello, World!"

    return
"""


def _create_project(name: str, base_dir: str) -> str:
    project_dir = os.path.join(os.path.abspath(base_dir), name)
    if os.path.exists(project_dir):
        raise ValueError(f"既に存在します: {project_dir}")

    game = os.path.join(project_dir, "game")
    images = os.path.join(project_dir, "images")
    audio = os.path.join(project_dir, "audio")
    for d in (game, images, audio):
        os.makedirs(d, exist_ok=True)

    save_dir = name.lower().replace(" ", "-") + "-1234567890"

    def _write(rel: str, content: str) -> None:
        with open(os.path.join(game, rel), "w", encoding="utf-8") as f:
            f.write(content)

    _write("options.rpy", PROJECT_TEMPLATE.format(name=name, save_dir=save_dir))
    _write("gui.rpy", GUI_TEMPLATE)
    _write("script.rpy", SCRIPT_TEMPLATE.format(name=name))

    return project_dir


def _run_game(project_path: str, sdk_path: str, no_display: bool) -> dict:
    sdk = _resolve_sdk(sdk_path)
    if not sdk:
        raise ValueError("Ren'Py SDK が見つかりません。RENPY_SDK を設定してください。")

    # SDK 同梱の python で renpy.py を起動する
    # （Linux: lib/py3-linux-x86_64/python, macOS: py3-mac-universal, Windows: py3-windows-x86_64）
    py_candidates = [
        os.path.join(sdk, "lib", "py3-linux-x86_64", "python"),
        os.path.join(sdk, "lib", "py3-mac-universal", "python"),
        os.path.join(sdk, "lib", "py3-windows-x86_64", "python.exe"),
        os.path.join(sdk, "lib", "py3-windows-x86_64", "python"),
    ]
    py = next((p for p in py_candidates if os.path.isfile(p)), None)
    if not py:
        raise ValueError(f"SDK の python が見つかりません: {sdk}")

    cmd = [py, os.path.join(sdk, "renpy.py"), os.path.abspath(project_path)]
    if no_display:
        # headless 検証: lint で構文・変数・画像参照をチェック
        cmd.append("lint")
    else:
        cmd.append("run")

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=15,
            cwd=sdk,
            env={**os.environ, "RENPY_SDK": sdk},
        )
    except subprocess.TimeoutExpired as exc:
        return {"status": "launched", "detail": "プロセスが起動中（タイムアウトで監視を中断）"}
    except FileNotFoundError as exc:
        raise ValueError(f"SDK の python が起動できません: {exc}") from exc

    return {
        "status": "exit",
        "returncode": proc.returncode,
        "stdout": (proc.stdout or "")[-2000:],
        "stderr": (proc.stderr or "")[-2000:],
    }


server = MCPServer(
    name=SERVER_NAME,
    title="Ren'Py MCP Server",
    version=VERSION,
    description="Ren'Py ビジュアルノベルプロジェクトを作成・解析・実行するための MCP サーバー",
    instructions=(
        "Ren'Py プロジェクトを操作します。project_path にはゲームのルートディレクトリ"
        "（game/ を含む）を指定してください。ゲーム実行には Ren'Py SDK が必要で、"
        "環境変数 RENPY_SDK か引数 sdk_path で指定できます。"
    ),
)


@server.tool()
def renpy_create_project(name: str, base_dir: str = os.path.expanduser("~/RenPy")) -> str:
    """新規 Ren'Py プロジェクトを作成する。

    Args:
        name: プロジェクト名（ディレクトリ名兼用）
        base_dir: 作成先のベースディレクトリ（既定: ~/RenPy）
    """
    project_dir = _create_project(name, base_dir)
    summary = project_summary(os.path.join(project_dir, "game"))
    return json.dumps(
        {"created": project_dir, **summary}, ensure_ascii=False, indent=2
    )


@server.tool()
def renpy_list_labels(project_path: str) -> str:
    """プロジェクト内の全ラベルを一覧する。"""
    game = _find_game_dir(project_path)
    els = find_elements_by_kind(game, "label")
    return format_elements(els, "label")


@server.tool()
def renpy_list_characters(project_path: str) -> str:
    """プロジェクト内の Character 定義を一覧する。"""
    game = _find_game_dir(project_path)
    els = find_elements_by_kind(game, "character")
    return format_elements(els, "character")


@server.tool()
def renpy_list_screens(project_path: str) -> str:
    """プロジェクト内の screen 定義を一覧する。"""
    game = _find_game_dir(project_path)
    els = find_elements_by_kind(game, "screen")
    return format_elements(els, "screen")


@server.tool()
def renpy_summary(project_path: str) -> str:
    """プロジェクトの概要（ファイル・ラベル・キャラ・スクリーン・警告）を返す。"""
    game = _find_game_dir(project_path)
    summary = project_summary(game)
    return json.dumps(summary, ensure_ascii=False, indent=2)


@server.tool()
def renpy_validate(project_path: str) -> str:
    """.rpy ファイルの構文チェック結果を返す。"""
    game = _find_game_dir(project_path)
    parsed = parse_project(game)
    total = len(parsed)
    bad = 0
    details = []
    for rf in parsed:
        if rf.issues:
            bad += 1
            for issue in rf.issues:
                details.append(f"{os.path.relpath(rf.path, game)}: {issue}")
    status = "OK" if bad == 0 else "ISSUES"
    return json.dumps(
        {
            "status": status,
            "files_checked": total,
            "files_with_issues": bad,
            "details": details,
        },
        ensure_ascii=False,
        indent=2,
    )


@server.tool()
def renpy_add_label(
    project_path: str,
    label: str,
    content: str,
    file: str = "script.rpy",
) -> str:
    """指定ファイルの末尾に label ブロックを追加する。

    Args:
        project_path: プロジェクトルート
        label: ラベル名
        content: ラベル本体（インデント不要。自動で4スペース付与）
        file: 追記先ファイル名（既定 script.rpy）
    """
    game = _find_game_dir(project_path)
    path = os.path.join(game, file)
    if not os.path.exists(path):
        raise ValueError(f"ファイルがありません: {path}")

    lines = [f"label {label}:"]
    for line in content.strip().splitlines():
        lines.append("    " + line)
    lines.append("")

    with open(path, "a", encoding="utf-8") as f:
        f.write("\n" + "\n".join(lines))

    return f"added label '{label}' -> {path}"


@server.tool()
def renpy_add_character(
    project_path: str,
    var_name: str,
    display_name: str,
    color: str = "#ffffff",
    file: str = "options.rpy",
) -> str:
    """Character 定義を追加する。

    Args:
        project_path: プロジェクトルート
        var_name: 変数名（例: riko）
        display_name: 表示名（例: リコ先輩）
        color: 名前表示色
        file: 追記先（既定 options.rpy）
    """
    game = _find_game_dir(project_path)
    path = os.path.join(game, file)
    if not os.path.exists(path):
        raise ValueError(f"ファイルがありません: {path}")

    line = f'define {var_name} = Character("{display_name}", color="{color}")\n'
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n" + line)

    return f"added character '{var_name}' ({display_name}) -> {path}"


@server.tool()
def renpy_sdk_path(sdk_path: str | None = None) -> str:
    """Ren'Py SDK の場所を確認する。"""
    resolved = _resolve_sdk(sdk_path)
    if resolved:
        return json.dumps({"sdk": resolved, "found": True}, ensure_ascii=False, indent=2)
    return json.dumps(
        {"sdk": None, "found": False, "hint": "RENPY_SDK 環境変数で指定してください"},
        ensure_ascii=False,
        indent=2,
    )


@server.tool()
def renpy_run(
    project_path: str,
    sdk_path: str | None = None,
    no_display: bool = False,
) -> str:
    """Ren'Py SDK でゲームを起動する（検証用に簡易起動）。

    Args:
        project_path: プロジェクトルート
        sdk_path: SDK パス（未指定なら自動検出）
        no_display: True なら画面なしで構文チェックのみ行う
    """
    result = _run_game(project_path, sdk_path or "", no_display)
    return json.dumps(result, ensure_ascii=False, indent=2)


# helper（module-level）
def find_elements_by_kind(game_dir: str, kind: str) -> list:
    els = []
    for rf in parse_project(game_dir):
        for el in rf.elements:
            if el.kind == kind:
                els.append({"name": el.name, "file": el.file, "line": el.line, "source": el.source})
    return els


def format_elements(els: list, kind: str) -> str:
    if not els:
        return f"no {kind} found"
    lines = [f"{el['name']:<30} {el['file']}:{el['line']}" for el in els]
    return "\n".join(lines)


def main() -> None:
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
