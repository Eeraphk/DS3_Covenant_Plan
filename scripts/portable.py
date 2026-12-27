"""Build the complete portable edition offline. Only read reviewed input files."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import tempfile
import time
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
NAME = "DS3_Covenant_Plan"
APP = "程序文件/apps/covenant/"
ATLAS = "程序文件/apps/atlas/"
ART = ATLAS + "bin/Release/Art/"
RUNTIME = "程序文件/runtime/"
DATE = (2000, 1, 1, 0, 0, 0)
KEYS = {"concord", "sunlight", "shackle", "swordgrass", "tongue", "dregs"}
LAUNCHERS = {"启动誓约胜利之剑.exe": "FARM", "启动全收集图鉴.exe": "ATLAS"}
BINARY = set(LAUNCHERS) | {ATLAS + "bin/Release/全收集图鉴.exe"}
SOURCE_LIST = "scripts/source-files.txt"
LOCK = "scripts/factory.sha256.json"
# Review this inventory separately from any build tree or user installation.
LOCK_HASH = "db9a27cfe718a844c0db115c8f9b15f5c4ebf19d19aaac3e8b448736a674c532"
EXCLUDED = {".git", ".vs", ".env", "__pycache__", "用户数据", "settings.json",
            "farm_progress.json", "farm_time.json", "startup.log", "run.jsonl"}
PRIVATE = re.compile(rb"(?i)(?:[a-z]:[\\/]+(?:users|documents and settings)[\\/]+|"
                     rb"route_[12]\d{7}_\d{6}_\d{6}|7656119\d{10}|"
                     rb"-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY|gh[pousr]_[a-zA-Z0-9]{30,})")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_json(file):
    return json.loads(file.read_bytes())


def check_name(name):
    p = PurePosixPath(name)
    require(p.parts and p.as_posix() == name and not p.is_absolute() and ".." not in p.parts
            and all(not set('\\:\x00').intersection(x) and not x.endswith((' ', '.')) for x in p.parts),
            f"非法路径 {name}")
    parts = {v.casefold() for v in p.parts}
    require(not parts.intersection(EXCLUDED) and p.suffix.lower() not in {
        ".pyc", ".avi", ".mp4", ".mkv", ".sav", ".sl2", ".bak", ".log", ".db", ".sqlite",
        ".pdb", ".pem", ".pfx", ".key", ".user", ".tmp", ".dmp", ".lnk"}, f"禁止打包 {name}")


def match_set(actual, expected, label):
    missing, extra = sorted(set(expected) - set(actual)), sorted(set(actual) - set(expected))
    issues = []
    if missing:
        issues.append(f"缺少 {len(missing)} 项 " + ", ".join(missing[:8]))
    if extra:
        issues.append(f"多余 {len(extra)} 项 " + ", ".join(extra[:8]))
    require(not issues, label + " / " + " / ".join(issues))


def regular(path):
    attrs = path.lstat()
    require(not getattr(attrs, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and (stat.S_ISREG(attrs.st_mode) or stat.S_ISDIR(attrs.st_mode)), f"拒绝链接或特殊文件 {path}")


def tree(root, expected, label, *, git=False):
    """Check directories too. Never follow a junction or ship the contents of .git."""
    regular(root)
    folders = {str(p) for f in expected for p in PurePosixPath(f).parents}
    seen = set()
    for base, dirs, files in os.walk(root, onerror=raise_io):
        parent = Path(base)
        for name in list(dirs) + files:
            file = parent / name
            if git and parent == root and name == ".git":
                if name in dirs:
                    dirs.remove(name)
                continue
            regular(file)
            key = file.relative_to(root).as_posix()
            check_name(key)
            if name in dirs:
                require(key in folders, f"{label} 多余目录 {key}")
            else:
                seen.add(key)
    match_set(seen, expected, label)


def raise_io(exc):
    raise exc


def portable_source(files):
    result = {}
    for name in files:
        if name in {"README.md", "NOTICE", "LICENSE", "使用说明.txt"} or name.startswith("使用指南/"):
            result[name] = name
        elif name.startswith("docs/"):
            result[name] = name
        elif name == "apps/atlas/NOTICE.txt":
            result[ATLAS + "bin/Release/NOTICE.txt"] = name
        elif name == "apps/atlas/Catalog/lifecycle.v1.tsv":
            result[ATLAS + "Catalog/lifecycle.v1.tsv"] = name
        elif name == LOCK:
            result["docs/factory.sha256.json"] = name
        elif name == "scripts/portable.lock":
            result["docs/portable.lock"] = name
        elif name.startswith("apps/covenant/"):
            rel = name.removeprefix("apps/covenant/")
            if ("/" not in rel and rel.endswith(".py")) or rel.startswith("ui/") or rel in {
                    "start.bat", "start_concord.bat", "default_routes.json"}:
                result[APP + rel] = name
    return result


def read_source():
    names = (ROOT / SOURCE_LIST).read_text("utf-8-sig").splitlines()
    require(len(names) == len({x.casefold() for x in names}), "源码清单重复")
    tree(ROOT, names, "源码", git=True)
    for name in names:
        if name == SOURCE_LIST:
            continue
        data = (ROOT / name).read_bytes()
        require(not PRIVATE.search(data) and not PRIVATE.search(data.replace(b'\0', b'')),
                f"请检查本机路径、账号或录制标识 {name}")
    require({SOURCE_LIST, LOCK, "scripts/Start.cs", "scripts/verify_routes.py",
             "README.md", "NOTICE", "LICENSE", "docs/assets.md", "docs/proxy_tools-BSD.txt",
             "使用指南/全收集图鉴-界面.png", "使用指南/誓约胜利之剑-界面.png"} <= set(names), "源码缺少交付文件")
    return set(names)


def lock():
    data = (ROOT / LOCK).read_bytes().replace(b"\r\n", b"\n")
    require(sha(data) == LOCK_HASH, "资源清单与已核准版本不符")
    files = json.loads(data)
    require(len(files) == len({k.casefold() for k in files}), "资源清单重名")
    for name, digest in files.items():
        check_name(name)
        require(bool(re.fullmatch("[0-9a-f]{64}", digest)), f"无效摘要 {name}")
    require(sum(k.startswith(ART) and k.endswith(".png") for k in files) == 1101, "图鉴图标数量不符")
    require(sum(k.startswith(RUNTIME) for k in files) == 1914, "运行库数量不符")
    return files


def checked_bytes(key, data, digest):
    require(sha(data) == digest, f"文件与核准清单不一致 {key}")
    return data


def zip_index(archive, expected):
    names = {}
    require(not archive.comment, "压缩包存在额外注释")
    for item in archive.infolist():
        name = item.filename
        require(name.startswith(NAME + "/") and not item.is_dir() and name == item.orig_filename, "原包目录不符")
        key = name[len(NAME) + 1:]
        check_name(key)
        require(key not in names and not stat.S_ISLNK(item.external_attr >> 16)
                and not item.flag_bits & 1 and not item.comment and not item.extra
                and item.file_size < 256 * 1024 * 1024, f"压缩包条目异常 {key}")
        names[key] = item
    match_set(names, expected, "便携 ZIP")
    return names


def write(root, name, data):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)


def materialize(inputs, target, files, released):
    """Copy just the pinned data/runtime. Even for ZIP input, never reuse app code or launchers."""
    if inputs.is_dir():
        tree(inputs, files, "出厂资源")
        for key, digest in files.items():
            write(target, key, checked_bytes(key, (inputs / key).read_bytes(), digest))
    else:
        regular(inputs)
        with ZipFile(inputs) as z:
            members = zip_index(z, released)
            for key, digest in files.items():
                write(target, key, checked_bytes(key, z.read(members[key]), digest))


def build_binaries(target, scratch, source):
    atlas = scratch / "atlas"
    for f in source:
        if f.startswith("apps/atlas/"):
            write(scratch, f.removeprefix("apps/"), (ROOT / f).read_bytes())
    write(atlas, "out/local-art/Inventory.ico", (target / ATLAS / "Inventory.ico").read_bytes())
    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    subprocess.run([ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", atlas / "build.ps1", "-Test"],
                   check=True, cwd=atlas)
    exe = "bin/Release/全收集图鉴.exe"
    write(target, ATLAS + exe, (atlas / exe).read_bytes())
    csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    for name, symbol in LAUNCHERS.items():
        icon = atlas / ("UI/Ember.ico" if symbol == "FARM" else "out/local-art/Inventory.ico")
        subprocess.run([csc, "/nologo", "/target:winexe", "/platform:x64", "/codepage:65001",
                        "/define:" + symbol, "/win32icon:" + str(icon), "/out:" + str(target / name),
                        ROOT / "scripts/Start.cs"], cwd=scratch, check=True)


def copy_content(name, rel):
    data = (ROOT / rel).read_bytes()
    if name == "README.md":
        data = data.replace("[下载 Windows 便携版](https://github.com/Eeraphk/DS3_Covenant_Plan/releases/download/v1.0.0/DS3_Covenant_Plan-Windows-x64.zip)".encode(),
                            "[下载与启动](#下载与启动)".encode())
    if name.endswith(".md"):
        data = data.replace(b"](../apps/atlas/Catalog/lifecycle.v1.tsv)",
                            "](../程序文件/apps/atlas/Catalog/lifecycle.v1.tsv)".encode())
        data = data.replace(b"](../scripts/factory.sha256.json)", b"](factory.sha256.json)")
        data = data.replace(b"](../scripts/portable.lock)", b"](portable.lock)")
    return data


def check_tree(target, expected):
    tree(target, expected, "便携目录")
    for name, digest in expected.items():
        checked_bytes(name, (target / name).read_bytes(), digest)


def finish_io(action, *args):
    """A Windows scanner can briefly hold a just-built executable or its parent."""
    for delay in (0.1, 0.2, 0.4, 0.8, 1.6, 2.0):
        try:
            return action(*args)
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(delay)
    return action(*args)  # Keep the error if this really is a permission issue.


@contextmanager
def scratch_dir(parent, prefix):
    temp = tempfile.TemporaryDirectory(dir=parent, prefix=prefix)
    try:
        yield Path(temp.name)
    finally:
        finish_io(temp.cleanup)


def pack(target, archive, hashes):
    """The published filename only appears after every member passes read-back."""
    archive.parent.mkdir(parents=True, exist_ok=True)
    require(not archive.exists(), f"文件已存在 {archive}")
    with scratch_dir(archive.parent, ".zip-") as directory:
        pending = directory / "candidate.zip"
        with ZipFile(pending, "x") as z:
            for key, digest in sorted(hashes.items()):
                data = checked_bytes(key, (target / key).read_bytes(), digest)
                z.writestr(ZipInfo(NAME + "/" + key, DATE), data, ZIP_DEFLATED, 6)
        with ZipFile(pending) as z:
            for key, item in zip_index(z, hashes).items():
                checked_bytes(key, z.read(item), hashes[key])
        finish_io(pending.rename, archive)
    with archive.open("rb") as f:
        print(archive.name, hashlib.file_digest(f, "sha256").hexdigest())


def build(inputs, target, archive=None, source_zip=None):
    require(not target.exists(), f"请选用不存在的输出目录 {target}")
    for dest in [target, archive, source_zip]:
        if dest is not None:
            require(not dest.is_relative_to(ROOT) and not dest.is_relative_to(inputs)
                    and not dest.exists(), f"输出应在源码和原料之外，不能覆盖已有文件 {dest}")
    for dest in [archive, source_zip]:
        if dest:
            require(not dest.is_relative_to(target), "压缩包不能写进便携目录")
    require(archive is None or archive != source_zip, "两个压缩包不能同名")
    source = read_source()
    source_hashes = {k: sha((ROOT / k).read_bytes()) for k in source}
    inputs_lock = lock()
    copies = portable_source(source)
    released = set(inputs_lock) | set(copies) | BINARY
    require(len(released) == len(copies) + len(inputs_lock) + len(BINARY), "文件清单重叠")
    target.parent.mkdir(parents=True, exist_ok=True)
    with scratch_dir(target.parent, "ds3-") as folder:
        stage = folder / NAME
        materialize(inputs, stage, inputs_lock, released)
        print("Verified factory files:", len(inputs_lock), flush=True)
        expected = dict(inputs_lock)
        for name, path in copies.items():
            payload = copy_content(name, path)
            write(stage, name, payload)
            expected[name] = sha(payload)
        build_binaries(stage, folder, source)
        for name in BINARY:
            data = (stage / name).read_bytes()
            require(data.startswith(b"MZ") and not PRIVATE.search(data.replace(b"\x00", b"")),
                    f"请检查 EXE 文件 {name}")
            expected[name] = sha(data)
        check_tree(stage, expected)
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("DS3_", "PYTHON"))}
        py = stage / RUNTIME / "python.exe"
        subprocess.run([py, "-B", "-X", "utf8", ROOT / "scripts/verify_routes.py"],
                       check=True, cwd=stage / APP, env=env)
        # Refuse any progress, screenshots or cache created during verification.
        check_tree(stage, expected)
        require(source == read_source() and
                all(sha((ROOT / k).read_bytes()) == h for k, h in source_hashes.items()), "构建期间源码发生变化")
        if source_zip:
            pack(ROOT, source_zip, source_hashes)
        if archive:
            pack(stage, archive, expected)
        finish_io(stage.rename, target)
        print("Complete edition:", len(expected), "files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path, help="New build folder, outside the repository")
    parser.add_argument("--inputs", type=Path, required=True, help="Same release ZIP or audited factory tree")
    parser.add_argument("--archive", type=Path, help="Optional new Windows ZIP")
    parser.add_argument("--source-zip", type=Path, help="Optional new clean source ZIP")
    args = parser.parse_args()
    build(args.inputs.resolve(), args.target.resolve(),
          args.archive.resolve() if args.archive else None,
          args.source_zip.resolve() if args.source_zip else None)
