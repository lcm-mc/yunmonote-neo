#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_nuitka.py —— 云墨笔记 (Yunmo Note) Nuitka 自动编译脚本

特性（自动兼容新更改，实时生成编译命令）：
  1. 自动发现 src/ 下的数据目录与数据文件并打包
     —— 新增语言文件、插件、QSS 主题、资源后无需改动脚本。
  2. 自动发现 src/ 下的 Python 包与顶层模块。
  3. 自动从 requirements.txt 推导需 --include-package 的动态导入依赖
     （tree-sitter*、language-tool-python 这类 importlib / lazy import 的包，
      静态分析看不到，必须显式包含；以后新增 tree-sitter 语法包会自动带入）。
  4. 自动定位带 nuitka 的构建 Python（含 MSVC/MinGW），支持 --python 覆盖，
     并在编译前校验依赖是否齐全。

输出：build_nuitka/YunmoNote.dist/ 目录形式、无控制台（--windows-console-mode=disable）。

用法：
    python build_nuitka.py               # 自动定位构建环境并编译
    python build_nuitka.py --python <py> # 指定构建 python（需已装 nuitka）
    python build_nuitka.py --clean       # 先清空旧构建产物（含 C 缓存）再编译
    python build_nuitka.py --dry-run     # 只生成并打印命令，不执行
    python build_nuitka.py --jobs 8      # 并行编译线程数（默认自动）
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# ---------------------------------------------------------------- 基础路径
ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
ENTRY = SRC / "main.py"
APP_NAME = "YunmoNote"
OUTPUT_DIR = ROOT / "build_nuitka"
# Nuitka 的输出目录名固定为入口模块名（main.py → main.dist / main.build），
# 而非 --output-filename（那只是 exe 文件名）。这里用 ENTRY.stem 保持自动兼容。
DIST_DIR = OUTPUT_DIR / f"{ENTRY.stem}.dist"
BUILD_DIR = OUTPUT_DIR / f"{ENTRY.stem}.build"
ICON = SRC / "favicon.ico"

# ---------------------------------------------------------------- 排除项
# 运行时生成的目录/文件，不能打进包里
SKIP_DIRS = {
    "__pycache__", "log", "pack", ".git", ".venv", "venv",
    ".idea", ".mypy_cache", ".pytest_cache",
}
# 运行时生成/修改的文件（config.json 会在 exe 旁重建）
SKIP_ROOT_FILES = {"config.json"}
# 顶层“独立脚本”：运行时用 `python <脚本>` 单独调用，需作为数据文件保留在 dist
STANDALONE_SCRIPTS = {"preview_subprocess.py"}

# 动态导入、静态分析看不到、必须显式包含的包（requirements.txt 之外的可在此补充）
EXTRA_DYNAMIC_PACKAGES: list[str] = []


# ---------------------------------------------------------------- 自动发现
def _rel(p: Path) -> str:
    """返回相对项目根的正斜杠路径（供命令行使用）。"""
    return p.relative_to(ROOT).as_posix()


def discover_data_dirs() -> list[Path]:
    """src/ 下所有非 Python 包、非排除项的目录（lang/plugins/qss/assets/data/…）。"""
    result = []
    for child in sorted(SRC.iterdir()):
        if not child.is_dir() or child.name in SKIP_DIRS:
            continue
        if (child / "__init__.py").exists():  # Python 包，走 --include-package
            continue
        result.append(child)
    return result


def discover_data_files() -> list[Path]:
    """src/ 根下所有非 .py 的数据文件，外加顶层独立脚本。"""
    result = []
    for child in sorted(SRC.iterdir()):
        if not child.is_file() or child.name in SKIP_ROOT_FILES:
            continue
        if child.name.endswith(".py"):  # 顶层 .py 由模块/脚本逻辑处理
            continue
        result.append(child)  # favicon.ico / node_api.js / style.qss / …
    for name in sorted(STANDALONE_SCRIPTS):
        p = SRC / name
        if p.is_file():
            result.append(p)
    return result


def discover_packages() -> list[str]:
    """src/ 下含 __init__.py 的包名（如 app）。"""
    result = []
    for child in sorted(SRC.iterdir()):
        if child.is_dir() and (child / "__init__.py").exists() and child.name not in SKIP_DIRS:
            result.append(child.name)
    return result


def discover_top_modules() -> list[str]:
    """src/ 根下的顶层模块名（不含入口与独立脚本，如 language_manager）。"""
    result = []
    for child in sorted(SRC.iterdir()):
        if not child.is_file() or not child.name.endswith(".py"):
            continue
        if child.name == "main.py" or child.name in STANDALONE_SCRIPTS:
            continue
        result.append(child.stem)
    return result


def discover_dynamic_packages() -> list[str]:
    """从 requirements.txt 推导 importlib / lazy import 的动态依赖包名。"""
    pkgs = list(EXTRA_DYNAMIC_PACKAGES)
    req = ROOT / "requirements.txt"
    if req.exists():
        for line in req.read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            name = re.split(r"[<>=!~;\[ ]", line, maxsplit=1)[0].strip().lower()
            if name.startswith("tree-sitter"):
                pkgs.append(name.replace("-", "_"))
            elif name == "language-tool-python":
                pkgs.append("language_tool_python")
    return list(dict.fromkeys(pkgs))  # 去重且保序


# ---------------------------------------------------------------- 构建环境
def has_nuitka(py: str) -> bool:
    try:
        return subprocess.run([py, "-c", "import nuitka"],
                              capture_output=True, timeout=120).returncode == 0
    except Exception:
        return False


def find_build_python(explicit: str | None) -> str:
    if explicit:
        if has_nuitka(explicit):
            return explicit
        sys.exit(f"错误：指定的 Python 未安装 nuitka：{explicit}")

    if has_nuitka(sys.executable):
        return sys.executable

    # 项目同级 / 项目内常见构建环境名
    for base in (ROOT.parent, ROOT):
        for name in ("ymn-build-env", "build-env", "build_env", "venv-build", ".venv", "venv"):
            py = base / name / "Scripts" / "python.exe" if os.name == "nt" else base / name / "bin" / "python"
            if py.is_file() and has_nuitka(str(py)):
                return str(py)

    sys.exit("错误：未找到带 nuitka 的 Python。请先 `pip install nuitka`，或用 --python 指定构建环境。")


def preflight_missing(py: str, pkgs: list[str]) -> list[str]:
    missing = []
    for pkg in pkgs:
        r = subprocess.run([py, "-c", f"import {pkg}"], capture_output=True, timeout=120)
        if r.returncode != 0:
            missing.append(pkg)
    return missing


# ---------------------------------------------------------------- 命令生成
def build_command(py: str, jobs: int) -> list[str]:
    cmd = [py, "-m", "nuitka", "--standalone", "--enable-plugin=pyside6",
           "--assume-yes-for-downloads",
           f"--output-dir={OUTPUT_DIR.as_posix()}",
           f"--output-filename={APP_NAME}.exe"]
    if os.name == "nt":
        cmd += ["--windows-console-mode=disable",
                f"--windows-icon-from-ico={_rel(ICON)}"]
    if jobs:
        cmd.append(f"--jobs={jobs}")

    for pkg in discover_packages():
        cmd.append(f"--include-package={pkg}")
    for mod in discover_top_modules():
        cmd.append(f"--include-module={mod}")
    for pkg in discover_dynamic_packages():
        cmd.append(f"--include-package={pkg}")

    for d in discover_data_dirs():
        cmd.append(f"--include-data-dir={_rel(d)}={d.name}")
    for f in discover_data_files():
        cmd.append(f"--include-data-file={_rel(f)}={f.name}")

    # 根目录说明文档与许可证（分发用，保留在 dist 根）
    for f in sorted(ROOT.glob("README*.MD")):
        cmd.append(f"--include-data-file={_rel(f)}={f.name}")
    lic = ROOT / "LICENSE"
    if lic.is_file():
        cmd.append(f"--include-data-file={_rel(lic)}=LICENSE")

    cmd.append(_rel(ENTRY))
    return cmd


# ---------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser(description="云墨笔记 Nuitka 自动编译")
    ap.add_argument("--python", help="构建用 Python 路径（需已装 nuitka）")
    ap.add_argument("--clean", action="store_true", help="先清空旧构建产物（含 C 缓存）")
    ap.add_argument("--dry-run", action="store_true", help="只生成并打印命令，不执行")
    ap.add_argument("--jobs", type=int, default=0, help="并行编译线程数（0=自动）")
    args = ap.parse_args()

    if not ENTRY.is_file():
        sys.exit(f"错误：找不到入口文件 {ENTRY}")

    py = find_build_python(args.python)
    print(f"[build] 构建 Python: {py}")

    data_dirs = discover_data_dirs()
    data_files = discover_data_files()
    packages = discover_packages()
    modules = discover_top_modules()
    dyn_pkgs = discover_dynamic_packages()

    print("[build] 自动发现的打包内容：")
    print("  数据目录 :", ", ".join(d.name for d in data_dirs) or "(无)")
    print("  数据文件 :", ", ".join(f.name for f in data_files) or "(无)")
    print("  Python 包:", ", ".join(packages) or "(无)")
    print("  顶层模块 :", ", ".join(modules) or "(无)")
    print("  动态依赖 :", ", ".join(dyn_pkgs) or "(无)")

    missing = preflight_missing(py, dyn_pkgs)
    if missing:
        sys.exit(
            "错误：构建环境缺少以下动态依赖包：\n  " + ", ".join(missing)
            + "\n请在该环境执行 `pip install -r requirements.txt` 后重试。"
        )

    # 清理旧产物：默认清 dist（保证数据文件与源码一致），--clean 连 C 缓存一起清
    if DIST_DIR.exists():
        print("[build] 清理旧输出", DIST_DIR.name)
        shutil.rmtree(DIST_DIR, ignore_errors=True)
    if args.clean:
        if DIST_DIR.exists():
            shutil.rmtree(DIST_DIR, ignore_errors=True)
        if BUILD_DIR.exists():
            print("[build] 清理 C 缓存", BUILD_DIR.name)
            shutil.rmtree(BUILD_DIR, ignore_errors=True)

    cmd = build_command(py, args.jobs)
    print("\n[build] 完整命令：")
    print("  " + " ".join(cmd) + "\n")

    if args.dry_run:
        print("[build] --dry-run：未执行。")
        return 0

    print("[build] 开始编译（首次较慢，请耐心等待）…")
    r = subprocess.run(cmd, cwd=ROOT)
    if r.returncode != 0:
        sys.exit(f"[build] 编译失败（退出码 {r.returncode}）")

    exe = DIST_DIR / f"{APP_NAME}.exe"
    print()
    print(f"[build] 编译成功！")
    print(f"  输出目录 : {DIST_DIR}")
    print(f"  可执行文件: {exe}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
