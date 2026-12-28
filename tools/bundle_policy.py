"""PyInstaller 与发布脚本共用的资源清单和运行时文件检查。构建数据只用标准库，校验 EXE 时使用 PyInstaller 自带的 pefile。"""

import hashlib
import json
import stat
from pathlib import Path, PurePosixPath
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = '_internal/build-manifest.json'


def source_digest(root):
    """对实际应用源码及构建输入取摘要，同版本未提交修改也会导致旧包失效。"""
    paths = [root / name for name in ('main.py', 'main.patched.spec', 'requirements.txt',
                                       'tools/bundle_policy.py', 'version.txt', 'LICENSE')]
    for folder in ('api', 'view', 'util', 'answer_questions', 'decryptencrypt', 'publicInfo', 'log'):
        paths.extend((root / folder).rglob('*.py'))
    paths.extend((root / 'config/defaults').glob('*.json'))
    for folder in ('assets', 'get token'):
        paths.extend(root / folder / name for name in RESOURCES[folder])
    return snapshot_digest({p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                            for p in paths if p.is_file()})


def write_manifest(app, source, paths):
    """只登记本次 COLLECT 列出的文件，不吸收目录中意外出现的个人文件。"""
    files = {}
    for path in paths:
        name = Path(path).as_posix()
        _check_name(name)
        files[name] = hashlib.sha256((app / name).read_bytes()).hexdigest()
    with (app / MANIFEST).open('x', encoding='utf-8') as stream:
        json.dump(dict(source=source, files=files), stream, sort_keys=True)

# 这些目录会出现在运行中的应用里，不允许递归复制。新增资源时逐项登记。
RESOURCES = {
    "config": ("config.json", "answer_lib.json", "word_pool.json"),
    "get token": (
        "FiddlerCore4.dll", "efd.dll", "libeay32.dll", "makecert.exe",
        "ssleay32.dll", "词达人token获取.exe",
        "fetch_token/__init__.py", "fetch_token/addon.py",
        "fetch_token/main.py", "fetch_token/proxy_manager.py",
    ),
    "assets": ("icon.ico", "img.png", "music.wav"),
}
ALLOWED = {f"{folder}/{name}".casefold() for folder, names in RESOURCES.items() for name in names}
CONFIG_KEYS = {
    "min_time", "max_time", "spend_min_time", "spend_max_time", "br_choices",
    "compat_mode", "accept_encoding", "version", "know_version", "read",
    "play_music", "music_path", "self_learn_lib", "self_learn_pool",
}


# 仅在逐项审核公开增量后更新。使用规范化 JSON，忽略缩进及系统换行差异。
PUBLIC_SNAPSHOTS = {
    "answer_lib.json": "3abc69416a308cc0f94852955301bff7c778e9945b95b2c41d865ee8a30687c8",
    "word_pool.json": "1d72347e6d7b33535626db26d975edc97a579bf321083627b07f5e1df596045e",
}


def snapshot_digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _defaults(root: Path, version: str):
    """发布资源只来自受版本管理的初始快照，不从开发者运行数据取值。"""
    result = {}
    folder = root / 'config' / 'defaults'
    if folder.is_symlink() or (hasattr(folder, "is_junction") and folder.is_junction()):
        raise ValueError("初始数据目录不能是链接")
    for name in RESOURCES["config"]:
        source = folder / name
        if source.is_symlink() or not source.is_file():
            raise ValueError(f"初始数据缺失或为链接: {name}")
        data = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"初始数据格式错误: {name}")
        if name == "config.json":
            if data.keys() != CONFIG_KEYS - {"version", "know_version"} or data["music_path"]:
                raise ValueError("发行默认设置字段不完整或含有本机信息")
            data.update(version=version, know_version=version)
        elif snapshot_digest(data) != PUBLIC_SNAPSHOTS.get(name):
            raise ValueError(f"发行资源未通过快照审核: {name}")
        result[f"config/{name}"] = (json.dumps(data, ensure_ascii=False, indent=2,
                                                allow_nan=False) + "\n").encode("utf-8")
    return result


def project_datas(root: Path, work: Path):
    """PyInstaller 只从源码配置中读取版本。运行时配置和学习记录不参与打包。"""
    config = json.loads((root / "config/config.json").read_text(encoding="utf-8"))
    version = config.get("version")
    if not isinstance(version, str) or not version or version != config.get("know_version"):
        raise ValueError("源码配置版本不一致")
    defaults = _defaults(root, version)
    result = []
    for folder, names in RESOURCES.items():
        for name in names:
            relative = Path(folder) / name
            if folder == "config":
                source = work / "release-config" / name
                source.parent.mkdir(parents=True, exist_ok=True)
                if source.is_symlink():
                    raise ValueError(f"临时资源不能是链接: {name}")
                source.write_bytes(defaults[relative.as_posix()])
            else:
                source = root / relative
            if not source.is_file() or source.is_symlink():
                raise ValueError(f"缺少资源或资源为链接: {relative}")
            result.append((str(source), relative.parent.as_posix()))
    return result


def _check_name(name: str):
    """兼容目录检查和 ZIP 检查，统一处理 Windows 大小写和分隔符。"""
    path = PurePosixPath(name.replace("\\", "/").casefold())
    if path.is_absolute() or ".." in path.parts or ":" in name:
        raise ValueError(f"非法发布路径: {name}")
    if ("runtime" in path.parts or "__pycache__" in path.parts or path.name.endswith((".log", ".pyc", ".pyo"))
            or ".log." in path.name
            or path.name.startswith(("token.txt", "word_cache.sqlite3", "wrong_memory.json"))):
        raise ValueError(f"包含运行时文件: {name}")
    # 目录扫描从 Easy_Cidaren/ 开始，ZIP 内多一层 Easy_Cidaren/。
    parts = path.parts
    if parts[:1] == ("easy_cidaren",):
        parts = parts[1:]
    if parts[:1] == ("_internal",):
        parts = parts[1:]
    relative = "/".join(parts)
    if parts and parts[0] in RESOURCES and relative not in ALLOWED:
        raise ValueError(f"未列入发布清单: {name}")
    return relative


def _check_executable(content, version):
    """只解析 Windows 版本资源，不启动程序。"""
    try:
        import pefile
    except ImportError as exc:
        raise ValueError("请用 .venv-build 运行发布脚本，版本校验需要 pefile") from exc
    major, minor, patch = map(int, version.split("."))
    expected = (major << 16 | minor, patch << 16)
    label = (version + ".0").encode("ascii")
    try:
        with pefile.PE(data=content, fast_load=True) as pe:
            pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
            numeric = [(f.FileVersionMS, f.FileVersionLS, f.ProductVersionMS, f.ProductVersionLS)
                       for f in pe.VS_FIXEDFILEINFO]
            strings = [(t.entries.get(b"FileVersion"), t.entries.get(b"ProductVersion"))
                       for group in pe.FileInfo for info in group for t in getattr(info, "StringTable", [])]
    except (pefile.PEFormatError, AttributeError, TypeError, IndexError, ValueError) as exc:
        raise ValueError("无法读取主程序版本资源") from exc
    if numeric != [expected * 2] or not strings or any(pair != (label, label) for pair in strings):
        raise ValueError(f"主程序版本与预期版本 {version} 不一致")


def _check_contents(files, prefix, expected_version):
    required = {"easy_cidaren.exe": "Easy_Cidaren.exe", "version.txt": "_internal/version.txt"}
    required.update({f"config/{name}": "_internal/config/" + name for name in RESOURCES["config"]})
    selected = {}
    actual = {}
    manifest = None
    seen = set()
    for name, read in files:
        relative = _check_name(name)
        key = PurePosixPath(name.replace("\\", "/")).as_posix().casefold()
        if key in seen:
            raise ValueError(f"发布路径重复: {name}")
        seen.add(key)
        local = name[len(prefix):]
        if local == MANIFEST:
            manifest = json.loads(read())
        else:
            if local != 'Easy_Cidaren.exe' and not local.startswith('_internal/'):
                raise ValueError(f'发布目录含额外文件: {name}')
            actual[local] = hashlib.sha256(read()).hexdigest()
        if relative in required:
            if name != prefix + required[relative]:
                raise ValueError(f"发布文件路径错误: {name}")
            selected[relative] = read
    if not isinstance(manifest, dict) or manifest.get('source') != source_digest(ROOT):
        raise ValueError('缺少构建清单或源码已变更，请重新构建')
    if manifest.get('files') != actual:
        raise ValueError('发行文件与构建清单不一致，存在新增、缺失或修改的文件')
    missing = required.keys() - selected.keys()
    if missing:
        raise ValueError("缺少发布文件: " + ", ".join(sorted(missing)))
    root = ROOT
    cfg = json.loads(selected["config/config.json"]())
    if not isinstance(cfg, dict) or not isinstance(cfg.get("version"), str):
        raise ValueError("缺少包内版本号")
    version = cfg["version"]
    if version != cfg.get("know_version") or (expected_version is not None and version != expected_version):
        raise ValueError("包内版本与预期版本不一致")
    for name, clean in _defaults(root, version).items():
        if selected[name]() != clean:
            raise ValueError(f"发布数据不是指定的初始快照: {name}")
    if selected["version.txt"]() != (root / "version.txt").read_bytes():
        raise ValueError("包内 version.txt 与源码不一致")
    _check_executable(selected["easy_cidaren.exe"](), version)


def check_directory(root: Path, expected_version=None):
    def files():
        for file in root.rglob("*"):
            if file.is_symlink() or (hasattr(file, "is_junction") and file.is_junction()):
                raise ValueError(f"发布目录包含链接: {file.relative_to(root)}")
            if file.is_file():
                yield file.relative_to(root).as_posix(), file.read_bytes
    _check_contents(files(), "", expected_version)


def check_archive(path: Path, expected_version=None):
    # 独立验证最终 ZIP，即使原 dist 目录已被删除或再次构建。
    with ZipFile(path) as archive:
        def files():
            for item in archive.infolist():
                if stat.S_ISLNK(item.external_attr >> 16):
                    raise ValueError(f"压缩包包含链接: {item.filename}")
                if not item.is_dir():
                    if not item.filename.startswith("Easy_Cidaren/"):
                        raise ValueError(f"压缩包目录错误: {item.filename}")
                    yield item.filename, lambda item=item: archive.read(item)
        _check_contents(files(), "Easy_Cidaren/", expected_version)
        if archive.testzip() is not None:
            raise ValueError("压缩包完整性检查失败")
