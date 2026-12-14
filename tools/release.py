#!/usr/bin/env python3
"""Easy_Cidaren 本地打包/发布辅助脚本。

子命令:
    check                 校验版本号在各文件中是否一致
    bump <x.y.z>          同时改 config.json 与 version.txt 的版本号
    build                 用 PyInstaller 打包（优先使用 .venv-build 环境）
    package               把 dist/Easy_Cidaren 压成 Easy_Cidaren_<版本>.zip
    publish               用 gh 创建 GitHub Release 并上传 zip
    all [x.y.z]           bump(可选) -> build -> package

常用示例:
    python tools/release.py check
    python tools/release.py bump 1.6.1
    python tools/release.py all 1.6.1

说明:
    * build 默认拒绝打包"脏"工作区；版本号文件(config.json / version.txt)的改动会被放行，
      因为 bump 本身就会改它们。
    * 发布是不可逆动作，publish 不会被 all 自动执行。
    * 版本号是校验关系：config.json 的 x.y.z 必须等于 version.txt 的 x.y.z.0。
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_JSON = ROOT / "config" / "config.json"
VERSION_TXT = ROOT / "version.txt"
DIST_DIR = ROOT / "dist"
APP_DIR = DIST_DIR / "Easy_Cidaren"
EXE_PATH = APP_DIR / "Easy_Cidaren.exe"
VENV_PYTHON = ROOT / ".venv-build" / "Scripts" / "python.exe"
# bump 会改这两个文件，打包时允许它们处于未提交状态
VERSION_FILES = {"config/config.json", "version.txt"}

VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


def _fail(msg: str) -> int:
    print(f"[错误] {msg}")
    return 1


def _ok(msg: str) -> None:
    print(f"[OK] {msg}")


def parse_version(text: str) -> tuple:
    """'1.6.1' -> (1, 6, 1, 0)；始终补齐到 4 段，非法输入抛 ValueError。"""
    if not text or not VERSION_RE.match(text.strip()):
        raise ValueError(f"版本号格式应为 x.y.z，收到: {text!r}")
    parts = [int(p) for p in text.strip().split(".")]
    return tuple(parts + [0])


def dotted4(parts: tuple) -> str:
    return ".".join(str(p) for p in parts)


# ---------------------------------------------------------------- 版本号读取/写入

def read_config_versions():
    data = json.loads(CONFIG_JSON.read_text(encoding="utf-8"))
    return data.get("version"), data.get("know_version")


def _search_group(pattern: str, text: str):
    match = re.search(pattern, text)
    return match.group(1) if match else None


def read_version_txt():
    text = VERSION_TXT.read_text(encoding="utf-8")
    filevers = _search_group(r"filevers=\(\s*(\d+,\s*\d+,\s*\d+,\s*\d+)\s*\)", text)
    prodvers = _search_group(r"prodvers=\(\s*(\d+,\s*\d+,\s*\d+,\s*\d+)\s*\)", text)
    file_version = _search_group(r"StringStruct\(u'FileVersion',\s*u'([^']+)'\)", text)
    product_version = _search_group(r"StringStruct\(u'ProductVersion',\s*u'([^']+)'\)", text)
    return {
        "filevers": tuple(int(x) for x in filevers.replace(" ", "").split(",")) if filevers else None,
        "prodvers": tuple(int(x) for x in prodvers.replace(" ", "").split(",")) if prodvers else None,
        "FileVersion": file_version,
        "ProductVersion": product_version,
    }


def write_version_txt(parts: tuple) -> str:
    a, b, c, d = parts
    text = VERSION_TXT.read_text(encoding="utf-8")
    text = re.sub(r"filevers=\(\s*\d+,\s*\d+,\s*\d+,\s*\d+\s*\)",
                  f"filevers=({a}, {b}, {c}, {d})", text)
    text = re.sub(r"prodvers=\(\s*\d+,\s*\d+,\s*\d+,\s*\d+\s*\)",
                  f"prodvers=({a}, {b}, {c}, {d})", text)
    ver4 = dotted4(parts)
    text = re.sub(r"(StringStruct\(u'FileVersion',\s*u')[^']+('\))",
                  lambda m: m.group(1) + ver4 + m.group(2), text)
    text = re.sub(r"(StringStruct\(u'ProductVersion',\s*u')[^']+('\))",
                  lambda m: m.group(1) + ver4 + m.group(2), text)
    return text


# ---------------------------------------------------------------- check

def cmd_check(_args) -> int:
    cfg_version, cfg_know = read_config_versions()
    vt = read_version_txt()
    problems = []

    if not cfg_version:
        problems.append("config.json 缺少 version 字段")
    elif not VERSION_RE.match(cfg_version):
        problems.append(f"config.json 的 version 格式不对: {cfg_version!r}")

    if cfg_version and cfg_know != cfg_version:
        problems.append(f"config.json 中 know_version({cfg_know}) != version({cfg_version})")

    if cfg_version and VERSION_RE.match(cfg_version):
        expect = parse_version(cfg_version)
        expect4 = dotted4(expect)
        if vt["filevers"] != expect:
            problems.append(f"version.txt 的 filevers={vt['filevers']}，应为 {expect}")
        if vt["prodvers"] != expect:
            problems.append(f"version.txt 的 prodvers={vt['prodvers']}，应为 {expect}")
        if vt["FileVersion"] != expect4:
            problems.append(f"version.txt 的 FileVersion={vt['FileVersion']!r}，应为 {expect4!r}")
        if vt["ProductVersion"] != expect4:
            problems.append(f"version.txt 的 ProductVersion={vt['ProductVersion']!r}，应为 {expect4!r}")
    else:
        problems.append("无法校验 version.txt：config.json 的 version 不可用")

    print(f"config.json : version={cfg_version}  know_version={cfg_know}")
    print(f"version.txt : filevers={vt['filevers']}  prodvers={vt['prodvers']}  "
          f"FileVersion={vt['FileVersion']}  ProductVersion={vt['ProductVersion']}")
    if problems:
        print("\n发现版本号不一致:")
        for item in problems:
            print(f"  - {item}")
        return 1
    _ok(f"版本号一致: {cfg_version}")
    return 0


# ---------------------------------------------------------------- bump

def cmd_bump(args) -> int:
    try:
        parts = parse_version(args.version)
    except ValueError as exc:
        return _fail(str(exc))

    data = json.loads(CONFIG_JSON.read_text(encoding="utf-8"))
    new_data = dict(data)
    new_data["version"] = args.version
    new_data["know_version"] = args.version
    old_txt = VERSION_TXT.read_text(encoding="utf-8")
    new_txt = write_version_txt(parts)

    if args.dry_run:
        print(f"[dry-run] 版本号将改为 {args.version}（未写入文件）")
        return 0

    if new_data != data:
        CONFIG_JSON.write_text(
            json.dumps(new_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if new_txt != old_txt:
        VERSION_TXT.write_text(new_txt, encoding="utf-8")

    print(f"[完成] 已把 config.json 与 version.txt 的版本号改为 {args.version}")
    return cmd_check(args)


# ---------------------------------------------------------------- build

def _find_python() -> Path:
    if VENV_PYTHON.exists():
        return VENV_PYTHON
    return Path(sys.executable)


def _dirty_files():
    out = subprocess.run(["git", "status", "--porcelain"], cwd=str(ROOT),
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    if out.returncode != 0:
        return None
    files = []
    for line in out.stdout.splitlines():
        if len(line) < 4:
            continue
        path = line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        path = path.strip('"')
        files.append(path)
    return files


def cmd_build(args) -> int:
    # 1) 版本号一致性
    if cmd_check(args) != 0:
        return _fail("版本号不一致，先执行 bump 或手工修正后再打包")

    # 2) 工作区检查（允许版本号文件自身的改动）
    if not args.allow_dirty:
        dirty = _dirty_files()
        if dirty is None:
            print("[警告] 不是 git 仓库或 git 不可用，跳过工作区检查")
        else:
            blocking = [f for f in dirty if f not in VERSION_FILES]
            if blocking:
                print("[错误] 工作区有未提交的改动，拒绝打包。请先提交，或加 --allow-dirty 强制打包：")
                for f in blocking:
                    print(f"  - {f}")
                return 1

    # 3) 构建环境检查
    python = _find_python()
    print(f"[信息] 使用解释器: {python}")
    if python != VENV_PYTHON:
        print("[警告] 未找到 .venv-build，将使用当前 Python；全局环境可能混入无关依赖")
    probe = subprocess.run([str(python), "-c", "import PyInstaller; print(PyInstaller.__version__)"],
                           capture_output=True, text=True)
    if probe.returncode != 0:
        return _fail("未安装 PyInstaller。在目标环境中执行: pip install pyinstaller")
    print(f"[信息] PyInstaller {probe.stdout.strip()}")

    if shutil.which("upx"):
        print("[信息] 检测到 UPX，将按 spec 配置压缩")
    else:
        print("[警告] 未找到 UPX，spec 中的 upx=True 不会生效，产物会偏大")

    # 4) 清理 build/ 再打包
    shutil.rmtree(ROOT / "build", ignore_errors=True)
    result = subprocess.run(
        [str(python), "-m", "PyInstaller", "main.patched.spec", "--noconfirm"],
        cwd=str(ROOT),
    )
    if result.returncode != 0:
        return _fail("PyInstaller 打包失败")

    # 5) 产物校验
    if not EXE_PATH.exists():
        return _fail(f"未生成预期产物: {EXE_PATH}")
    bundled_cfg = APP_DIR / "_internal" / "config" / "config.json"
    if bundled_cfg.exists():
        bundled_version = json.loads(bundled_cfg.read_text(encoding="utf-8")).get("version")
        expected_version, _ = read_config_versions()
        if bundled_version != expected_version:
            return _fail(f"产物内 config.json 版本({bundled_version})与源码({expected_version})不一致")
        _ok(f"产物版本校验通过: {bundled_version}")
    else:
        print(f"[警告] 产物内未找到 {bundled_cfg}")

    size_mb = sum(f.stat().st_size for f in APP_DIR.rglob("*") if f.is_file()) / 1024 / 1024
    _ok(f"打包完成: {APP_DIR} ({size_mb:.0f} MB)")
    return 0


# ---------------------------------------------------------------- package

def cmd_package(_args) -> int:
    version, _ = read_config_versions()
    if not (APP_DIR / "Easy_Cidaren.exe").exists():
        return _fail("dist/Easy_Cidaren 尚未打包，请先执行 build")
    zip_path = DIST_DIR / f"Easy_Cidaren_{version}.zip"
    zip_path.unlink(missing_ok=True)
    # 保留顶层 Easy_Cidaren/ 目录，解压后得到干净的一个文件夹
    shutil.make_archive(str(DIST_DIR / f"Easy_Cidaren_{version}"), "zip",
                        root_dir=str(DIST_DIR), base_dir="Easy_Cidaren")
    size_mb = zip_path.stat().st_size / 1024 / 1024
    _ok(f"已生成 {zip_path} ({size_mb:.0f} MB)")
    return 0


# ---------------------------------------------------------------- publish

def cmd_publish(args) -> int:
    version, _ = read_config_versions()
    zip_path = DIST_DIR / f"Easy_Cidaren_{version}.zip"
    if not zip_path.exists():
        return _fail(f"找不到 {zip_path}，请先执行 package")

    if shutil.which("gh") is None:
        return _fail("未找到 gh CLI。安装后执行 gh auth login，或手动在网页上传 "
                     f"{zip_path}")

    auth = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True)
    if auth.returncode != 0:
        return _fail("gh 尚未登录。先执行 gh auth login，或手动在网页上传 zip")

    notes = args.notes or f"v{version}"
    result = subprocess.run(
        ["gh", "release", "create", version, str(zip_path),
         "--title", f"v{version}", "--notes", notes],
        cwd=str(ROOT),
    )
    if result.returncode != 0:
        return _fail("创建 Release 失败")
    _ok(f"已发布 Release {version}")
    return 0


# ---------------------------------------------------------------- all

def cmd_all(args) -> int:
    if args.version:
        bump_args = argparse.Namespace(version=args.version, dry_run=False)
        if cmd_bump(bump_args) != 0:
            return 1
    if cmd_build(args) != 0:
        return 1
    return cmd_package(args)


# ---------------------------------------------------------------- 入口

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Easy_Cidaren 本地打包发布脚本")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="校验版本号是否一致")
    p_check.set_defaults(func=cmd_check)

    p_bump = sub.add_parser("bump", help="修改版本号")
    p_bump.add_argument("version", help="新版本号，如 1.6.1")
    p_bump.add_argument("--dry-run", action="store_true", help="只显示不写入")
    p_bump.set_defaults(func=cmd_bump)

    def add_build_flags(p):
        p.add_argument("--allow-dirty", action="store_true", help="允许脏工作区打包")

    p_build = sub.add_parser("build", help="PyInstaller 打包")
    add_build_flags(p_build)
    p_build.set_defaults(func=cmd_build)

    p_package = sub.add_parser("package", help="压成 zip")
    p_package.set_defaults(func=cmd_package)

    p_publish = sub.add_parser("publish", help="创建 GitHub Release 并上传")
    p_publish.add_argument("--notes", default="", help="Release 说明")
    p_publish.set_defaults(func=cmd_publish)

    p_all = sub.add_parser("all", help="bump(可选) -> build -> package")
    p_all.add_argument("version", nargs="?", help="新版本号，可选")
    add_build_flags(p_all)
    p_all.set_defaults(func=cmd_all)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
