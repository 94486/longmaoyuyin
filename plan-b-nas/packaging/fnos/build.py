#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 plan-b-nas 服务端打成 fnOS 可安装的 .fpk。

做的事：
  1. 读 server/VERSION，生成临时目录 .build/dingvoice-nas（模板 + 渲染 {{VERSION}}）
  2. 放入 幂等/可替换素材：Docker 镜像 tar（.out/dingvoice-nas-image.tar）、识别模型（server/models）
  3. 调 bin/fnpack.exe build 生成 fpk
  4. 修正 fpk 内权限（cmd/* 必须 0755）+ 校验结构、版本、checksum、app.tgz 内容、镜像 tag
  5. 产物放到 plan-b-nas/dist-fpk/dingvoice-nas_<version>_x86.fpk

用法：
  python packaging/fnos/build.py --check                  # 只做打包前自检
  python packaging/fnos/build.py                          # 有 .out 镜像就嵌入，有模型就嵌入
  python packaging/fnos/build.py --with-image             # 强制要求嵌入镜像（缺了报错）
  python packaging/fnos/build.py --no-image --no-models   # 仅验证模板/脚本的轻量壳包
  python packaging/fnos/build.py --keep-stage             # 保留 .build 现场方便排查

（纯标准库，无第三方依赖；Windows / Linux 都能跑，Windows 上调用 bin/fnpack.exe。）
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]                      # plan-b-nas/
SERVER = ROOT / "server"
TEMPLATE = HERE / "dingvoice-nas"
BUILD_DIR = HERE / ".build"
STAGE = BUILD_DIR / "dingvoice-nas"
OUT_DIR = ROOT / "dist-fpk"
IMAGE_TAR = HERE / ".out" / "dingvoice-nas-image.tar"

APPNAME = "dingvoice-nas"
PLATFORM = "x86"
DISPLAY_NAME = "龙猫语音助手 · NAS 版"

REQUIRED_TEMPLATE = [
    "manifest",
    "config/privilege",
    "config/resource",
    "cmd/main",
    "cmd/install_init",
    "cmd/install_callback",
    "cmd/uninstall_init",
    "cmd/uninstall_callback",
    "cmd/upgrade_init",
    "cmd/upgrade_callback",
    "cmd/config_init",
    "cmd/config_callback",
    "ICON.PNG",
    "ICON_256.PNG",
    "app/ui/config",
    "app/ui/images/icon_64.png",
    "app/ui/images/icon_256.png",
    "app/config.template.json",
    "app/docker/docker-compose.yaml",
]
CMD_SCRIPTS = [n for n in REQUIRED_TEMPLATE if n.startswith("cmd/")]
MODEL_DIRS = ("streaming-zipformer", "sense-voice")
MODEL_PATTERNS = {
    "streaming-zipformer": ["tokens.txt", "encoder*.onnx", "decoder*.onnx", "joiner*.onnx"],
    "sense-voice": ["tokens.txt", "model*.onnx"],
}
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")

VERBOSE = True


def step(msg: str) -> None:
    print(f"\n==> {msg}")


def ok(msg: str) -> None:
    print(f"  ok {msg}")


def warn(msg: str) -> None:
    print(f"  !! {msg}")


def die(msg: str, code: int = 1):
    print(f"  xx {msg}", file=sys.stderr)
    sys.exit(code)


def find_fnpack() -> Path | None:
    for name in ("fnpack.exe", "fnpack"):
        p = HERE / "bin" / name
        if p.is_file():
            return p
    which = shutil.which("fnpack")
    return Path(which) if which else None


def read_version() -> str:
    f = SERVER / "VERSION"
    if not f.is_file():
        die(f"缺少版本文件：{f}")
    version = f.read_text(encoding="utf-8").strip()
    if not VERSION_RE.match(version):
        die(f"VERSION 必须是 x.y.z 形式（fnOS manifest 要求）：{version!r}")
    return version


def read_image_tags(tar_path: Path) -> list[str]:
    """读 docker save tar 里的 manifest.json → 所有 RepoTags。"""
    try:
        with tarfile.open(tar_path, mode="r:") as tf:
            m = tf.getmember("manifest.json")
            data = json.loads(tf.extractfile(m).read().decode("utf-8"))
        tags: list[str] = []
        for item in data:
            tags.extend(item.get("RepoTags") or [])
        return tags
    except KeyError:
        return []
    except Exception as e:  # noqa: BLE001
        warn(f"读取镜像 tar 失败：{e}")
        return []


def check_models() -> list[str]:
    """返回缺失项描述；空列表表示齐全。"""
    missing: list[str] = []
    base = SERVER / "models"
    for name in MODEL_DIRS:
        d = base / name
        if not d.is_dir():
            missing.append(f"缺少模型目录 {d}")
            continue
        for pat in MODEL_PATTERNS[name]:
            hits = [p for p in d.glob(pat) if p.is_file() and p.stat().st_size > 0]
            if not hits:
                missing.append(f"{d} 缺少 {pat}")
    return missing


def dir_size_mb(path: Path) -> float:
    total = 0
    for p in path.rglob("*"):
        if p.is_file():
            total += p.stat().st_size
    return total / (1024 * 1024)


def preflight(with_image: bool, with_models: bool) -> bool:
    """打包前自检。返回 True 表示通过。"""
    problems: list[str] = []
    version = None
    try:
        version = read_version()
    except SystemExit:
        problems.append("server/VERSION 缺失或不是 x.y.z")

    # 模板文件
    for rel in REQUIRED_TEMPLATE:
        p = TEMPLATE / rel
        if not p.is_file() or p.stat().st_size == 0:
            if rel == "app/ui/images/icon_64.png" or rel == "app/ui/images/icon_256.png":
                problems.append(f"缺少图标：{rel}")
            else:
                problems.append(f"缺少模板文件：{rel}")

    if not find_fnpack():
        problems.append(f"缺少 fnpack：{HERE / 'bin' / 'fnpack.exe'}")

    # manifest 基本校验
    mf = TEMPLATE / "manifest"
    if mf.is_file():
        text = mf.read_text(encoding="utf-8")
        if "{{VERSION}}" not in text:
            problems.append("manifest 没有 {{VERSION}} 占位符")
        for key in ("appname", "display_name", "platform", "source", "desktop_uidir", "desktop_applaunchname", "service_port"):
            if not re.search(rf"^{key}\s*=", text, re.M):
                problems.append(f"manifest 缺少字段 {key}")

    # config.template.json / ui/config / commands.json
    ct = TEMPLATE / "app" / "config.template.json"
    if ct.is_file():
        try:
            cfg = json.loads(ct.read_text(encoding="utf-8"))
            pw = (((cfg.get("admin") or {}).get("password")) or "")
            if pw != "__ADMIN_PASSWORD__":
                problems.append("config.template.json 的 admin.password 必须是 __ADMIN_PASSWORD__（首次启动随机替换）")
            if (cfg.get("asr") or {}).get("kind") != "sherpa":
                problems.append("config.template.json 的 asr.kind 应为 sherpa")
            if not ((cfg.get("asr") or {}).get("rescore") or {}).get("enabled"):
                problems.append("config.template.json 的 asr.rescore.enabled 应为 true")
        except Exception as e:  # noqa: BLE001
            problems.append(f"config.template.json 不是合法 JSON：{e}")

    ui = TEMPLATE / "app" / "ui" / "config"
    if ui.is_file():
        try:
            uc = json.loads(ui.read_text(encoding="utf-8"))
            entries = uc.get(".url") or {}
            if len(entries) != 1:
                problems.append("app/ui/config 的 .url 应只有 1 个入口")
            for key, val in entries.items():
                if not key.startswith(APPNAME + "."):
                    problems.append(f"ui/config 入口 key 必须以 appname 前缀开头：{key}")
                if val.get("icon") != "images/icon_{0}.png":
                    problems.append("ui/config icon 应为 images/icon_{0}.png")
                if str(val.get("port")) != "8767":
                    problems.append("ui/config port 应为 8767")
        except Exception as e:  # noqa: BLE001
            problems.append(f"app/ui/config 不是合法 JSON：{e}")

    cmdj = SERVER / "commands.json"
    if not cmdj.is_file():
        problems.append(f"缺少 {cmdj}")
    else:
        try:
            c = json.loads(cmdj.read_text(encoding="utf-8"))
            if not c.get("commands"):
                problems.append("commands.json 里没有 commands")
        except Exception as e:  # noqa: BLE001
            problems.append(f"commands.json 不是合法 JSON：{e}")

    # 模型 / 镜像
    if with_models:
        problems.extend(check_models())
    if with_image:
        if not IMAGE_TAR.is_file() or IMAGE_TAR.stat().st_size < 1024 * 1024:
            problems.append(f"缺少离线镜像 {IMAGE_TAR}（先在 WSL 跑 build-image.sh --save）")
        elif version:
            tags = read_image_tags(IMAGE_TAR)
            want = f"{APPNAME}:{version}"
            if tags and want not in tags:
                problems.append(f"镜像 tar 的 tag 与版本不一致：期望 {want}，实际 {tags}（用 build-image.sh --save 重建）")

    if problems:
        print("打包前自检发现问题：", file=sys.stderr)
        for p in problems:
            print(f"  [x] {p}", file=sys.stderr)
        return False
    print("打包前自检通过：")
    print(f"  - 版本 {version}，模板 {TEMPLATE}")
    print(f"  - fnpack：{find_fnpack()}")
    print(f"  - 模型：{'齐全（%.0f MB）' % dir_size_mb(SERVER / 'models') if with_models else '跳过（--no-models）'}")
    if with_image:
        print(f"  - 镜像：{IMAGE_TAR}（{IMAGE_TAR.stat().st_size / 1048576:.1f} MB，tag 含 {APPNAME}:{version}）")
    else:
        print("  - 镜像：跳过（--no-image 或缺少 .out 镜像）")
    return True


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def render_version(stage: Path, version: str) -> None:
    """替换 stage 里所有小文本文件中的 {{VERSION}}。"""
    needle = b"{{VERSION}}"
    repl = version.encode("ascii")
    changed = []
    for p in stage.rglob("*"):
        if not p.is_file() or p.stat().st_size > 512 * 1024:
            continue
        if p.suffix.lower() in (".onnx", ".png", ".jpg", ".tar", ".gz", ".fpk", ".bin"):
            continue
        data = p.read_bytes()
        if needle in data:
            p.write_bytes(data.replace(needle, repl))
            changed.append(str(p.relative_to(stage)))
    if "manifest" not in "\n".join(changed):
        die("渲染版本失败：manifest 里没找到 {{VERSION}}")


def stage_build(version: str, with_image: bool, with_models: bool) -> None:
    if BUILD_DIR.exists():
        # 只清自己的 stage，不碰 .out
        shutil.rmtree(BUILD_DIR, ignore_errors=True)
    BUILD_DIR.mkdir(parents=True, exist_ok=True)

    step("1/4 复制模板到 .build 并渲染版本")
    shutil.copytree(TEMPLATE, STAGE, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
    render_version(STAGE, version)
    ok(f"stage：{STAGE}")

    step("2/4 放入命令表 / 模型 / 镜像")
    shutil.copy2(SERVER / "commands.json", STAGE / "app" / "commands.json")
    ok("已放入 commands.json")

    if with_models:
        models_dst = STAGE / "app" / "models"
        models_dst.mkdir(parents=True, exist_ok=True)
        for name in MODEL_DIRS:
            src = SERVER / "models" / name
            dst = models_dst / name
            t0 = time.time()
            shutil.copytree(
                src, dst,
                ignore=shutil.ignore_patterns("README.md", "*.md", "__pycache__", ".DS_Store"),
            )
            ok(f"模型 {name} → app/models/{name}（{dir_size_mb(dst):.0f} MB，{time.time() - t0:.1f}s）")
    else:
        warn("按 --no-models 跳过模型（只有开发/结构验证用；这样的 fpk 装到 NAS 上 start 会报缺模型）")

    if with_image:
        dst = STAGE / "app" / "docker" / "dingvoice-nas-image.tar"
        dst.parent.mkdir(parents=True, exist_ok=True)
        t0 = time.time()
        shutil.copy2(IMAGE_TAR, dst)
        ok(f"镜像 → app/docker/dingvoice-nas-image.tar（{dst.stat().st_size / 1048576:.1f} MB，{time.time() - t0:.1f}s）")
    else:
        warn("未嵌入 Docker 镜像（--no-image 或缺少 .out 镜像）：仅是壳包，NAS 上需本机已有镜像才能启动")


def run_fnpack(version: str) -> Path:
    step("3/4 调 fnpack build 生成 fpk")
    fnpack = find_fnpack()
    if not fnpack:
        die("找不到 fnpack（packaging/fnos/bin/fnpack.exe）")
    # fnpack 会把 stage 目录名当 appname；输出 <appname>.fpk
    for old in STAGE.glob("*.fpk"):
        old.unlink()
    # fnpack 会在系统 TMP 里建 fnpack.<ms> 临时目录（受限环境/沙箱里可能 Access denied）；
    # 明确指到 .build/fnpack-tmp，确保一定可写。
    fnpack_tmp = BUILD_DIR / "fnpack-tmp"
    fnpack_tmp.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["TMP"] = env["TEMP"] = env["TMPDIR"] = str(fnpack_tmp)
    proc = subprocess.run([str(fnpack), "build"], cwd=str(STAGE), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env)
    out = (proc.stdout or "") + (proc.stderr or "")
    if VERBOSE:
        print("  " + "\n  ".join(line for line in out.strip().splitlines()[:30]))
    if proc.returncode != 0:
        die(f"fnpack build 失败（exit {proc.returncode}）")
    fpks = sorted(STAGE.glob("*.fpk"), key=lambda p: p.stat().st_mtime)
    if not fpks:
        die("fnpack build 没产出 .fpk")
    fpk = fpks[-1]
    ok(f"fnpack 产出：{fpk.name}（{fpk.stat().st_size / 1048576:.1f} MB）")
    return fpk


def fix_permissions(src_fpk: Path, dst_fpk: Path) -> None:
    """fnpack 在 Windows 上打出的 tar 会丢掉 Unix 权限位：cmd/* 必须 0755，否则系
    统调不起生命周期脚本。重写一份 tar.gz，只改权限，其它字段原样保留。"""
    n = 0
    with tarfile.open(src_fpk, "r:gz") as tin, tarfile.open(dst_fpk, "w:gz", format=tarfile.GNU_FORMAT) as tout:
        for m in tin.getmembers():
            name = m.name
            if m.isdir():
                m.mode = 0o755
            elif name in CMD_SCRIPTS or name.startswith("cmd/"):
                m.mode = 0o755
            elif m.isfile():
                m.mode = 0o644
            if m.isdir():
                tout.addfile(m)
            elif m.isfile():
                f = tin.extractfile(m)
                if f is None:
                    die(f"读取 fpk 成员失败：{name}")
                data = f.read()
                m.size = len(data)
                tout.addfile(m, io.BytesIO(data))
            else:
                tout.addfile(m)
            n += 1
    ok(f"重写权限位：{n} 个成员（cmd/* 0755，其余 0644）")


def verify_fpk(fpk: Path, version: str, with_image: bool, with_models: bool) -> None:
    step("校验 fpk 结构 / 权限 / checksum / app.tgz 内容")
    with tarfile.open(fpk, "r:gz") as tf:
        members = {m.name.lstrip("./"): m for m in tf.getmembers()}

        for must in ("manifest", "app.tgz", "cmd/main", "ICON.PNG", "ICON_256.PNG",
                     "config/privilege", "config/resource"):
            if must not in members:
                die(f"fpk 缺少 {must}")

        manifest = tf.extractfile(members["manifest"]).read().decode("utf-8", errors="replace")
        fields = {}
        for line in manifest.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                fields[k.strip()] = v.strip()
        if fields.get("appname") != APPNAME:
            die(f"manifest.appname 应为 {APPNAME}：{fields.get('appname')!r}")
        if fields.get("version") != version:
            die(f"manifest.version 应为 {version}：{fields.get('version')!r}")
        if fields.get("display_name") != DISPLAY_NAME:
            die(f"manifest.display_name 异常：{fields.get('display_name')!r}")
        if "{{VERSION}}" in manifest:
            die("manifest 里仍有未渲染的 {{VERSION}}")
        ok(f"manifest：{fields.get('appname')} {fields.get('version')} / {fields.get('display_name')}")

        # checksum（fnpack 写在 manifest 里；不同版本字段名可能是 md5 / checksum）
        ck_key = next((k for k in fields if "checksum" in k.lower() or "md5" in k.lower()), None)
        if ck_key:
            app_md5 = hashlib.md5(tf.extractfile(members["app.tgz"]).read()).hexdigest()
            got = fields[ck_key].lower()
            if got != app_md5:
                die(f"manifest.{ck_key}={got} 与 app.tgz md5={app_md5} 不一致")
            ok(f"manifest.{ck_key} == md5(app.tgz)（{app_md5}）")
        else:
            warn("manifest 里没有 checksum/md5 字段（跳过该校验）")

        # 权限位
        for name in ("cmd/main", "cmd/install_init", "cmd/install_callback", "cmd/uninstall_init",
                     "cmd/uninstall_callback", "cmd/upgrade_init", "cmd/upgrade_callback"):
            m = members.get(name)
            if m is None:
                die(f"fpk 缺少 {name}")
            if m.mode & 0o111 == 0:
                die(f"{name} 没有可执行权限（mode={oct(m.mode)}）")
        if members["manifest"].mode & 0o004 == 0:
            warn("manifest 权限位不是全局可读")
        ok("cmd/* 均为可执行（0755）")

        # cmd/main 里的镜像 tag 与版本一致（cmd/ 在 fpk 顶层，不在 app.tgz 里）
        main_txt = tf.extractfile(members["cmd/main"]).read().decode("utf-8", errors="replace")
        if f"IMAGE=\"{APPNAME}:{version}\"" not in main_txt:
            die("cmd/main 的 IMAGE 与版本不一致")
        if "{{VERSION}}" in main_txt:
            die("cmd/main 里仍有未渲染的 {{VERSION}}")
        ok(f"cmd/main IMAGE={APPNAME}:{version}")

        # app.tgz 内容
        app_member = members["app.tgz"]
        tmp = BUILD_DIR / "_app_check.tgz"
        with tf.extractfile(app_member) as src, open(tmp, "wb") as dst:
            shutil.copyfileobj(src, dst)
        try:
            with tarfile.open(tmp, "r:gz") as atf:
                anames = set(m.name.lstrip("./") for m in atf.getmembers())
                must_have = ["ui/config", "ui/images/icon_64.png", "ui/images/icon_256.png",
                              "config.template.json", "commands.json", "docker/docker-compose.yaml"]
                if with_image:
                    must_have.append("docker/dingvoice-nas-image.tar")
                if with_models:
                    must_have += [
                        "models/streaming-zipformer/tokens.txt",
                        "models/sense-voice/tokens.txt",
                    ]
                for must in must_have:
                    if must not in anames:
                        die(f"app.tgz 缺少 {must}")
                if with_models:
                    for name in MODEL_DIRS:
                        for pat in MODEL_PATTERNS[name]:
                            if not any(n.startswith(f"models/{name}/") and Path(n).match(f"models/{name}/{pat}") for n in anames):
                                die(f"app.tgz 的 models/{name}/ 缺少 {pat}")
                # 渲染检查（ui/config 里不能残留占位符）
                if "{{VERSION}}" in atf.extractfile(atf.getmember("ui/config")).read().decode("utf-8", errors="replace"):
                    die("ui/config 里仍有未渲染的 {{VERSION}}")
                sizes = {m.name.lstrip("./"): m.size for m in atf.getmembers() if m.isfile()}
                ok(f"app.tgz：{len(anames)} 个条目；image={'有' if with_image else '无'} models={'有' if with_models else '无'}")
                if with_image:
                    ok(f"  docker/dingvoice-nas-image.tar {sizes.get('docker/dingvoice-nas-image.tar', 0) / 1048576:.1f} MB")
                if with_models:
                    tot = sum(v for k, v in sizes.items() if k.startswith("models/"))
                    ok(f"  models/ 合计 {tot / 1048576:.0f} MB")
        finally:
            tmp.unlink(missing_ok=True)

    ok(f"fpk 校验通过（{fpk.name}，sha256 {sha256_file(fpk)[:16]}…）")


def main() -> None:
    ap = argparse.ArgumentParser(description="打包 龙猫语音助手 · NAS 版 fnOS fpk")
    ap.add_argument("--check", action="store_true", help="只做打包前自检，不打包")
    ap.add_argument("--with-image", action="store_true", help="强制嵌入 .out/dingvoice-nas-image.tar（缺失即报错）")
    ap.add_argument("--no-image", action="store_true", help="不嵌入镜像（壳包，仅开发验证）")
    ap.add_argument("--no-models", action="store_true", help="不嵌入模型（壳包，仅开发验证）")
    ap.add_argument("--keep-stage", action="store_true", help="保留 .build 现场")
    ap.add_argument("--out", default="", help="自定义输出路径（默认 dist-fpk/dingvoice-nas_<ver>_x86.fpk）")
    args = ap.parse_args()

    version = read_version()

    if args.no_image and args.with_image:
        die("--with-image 与 --no-image 不能同时用")
    if args.with_image:
        with_image = True
    elif args.no_image:
        with_image = False
    else:
        with_image = IMAGE_TAR.is_file()
        if not with_image:
            warn(f"没找到 {IMAGE_TAR}，本次不嵌镜像（想打完整包先跑 build-image.sh --save）")
    with_models = not args.no_models

    if args.check:
        sys.exit(0 if preflight(with_image, with_models) else 1)
    if not preflight(with_image, with_models):
        sys.exit(1)

    print(f"\n打包 {DISPLAY_NAME}：版本 {version}，镜像={'嵌入' if with_image else '不嵌入'}，模型={'嵌入' if with_models else '不嵌入'}")
    t0 = time.time()
    stage_build(version, with_image, with_models)
    raw_fpk = run_fnpack(version)

    fix_permissions(raw_fpk, BUILD_DIR / "dingvoice-nas_perm.fpk")
    verified_fpk = BUILD_DIR / "dingvoice-nas_perm.fpk"
    verify_fpk(verified_fpk, version, with_image, with_models)

    # 4/4 输出
    step("4/4 输出到 dist-fpk")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = Path(args.out) if args.out else OUT_DIR / f"{APPNAME}_{version}_{PLATFORM}.fpk"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        old = OUT_DIR / "old"
        old.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        archived = old / f"{out_path.stem}_{stamp}{out_path.suffix}"
        shutil.move(str(out_path), str(archived))
        warn(f"旧包已归档：{archived}")
    shutil.copy2(verified_fpk, out_path)

    if not args.keep_stage:
        shutil.rmtree(BUILD_DIR, ignore_errors=True)

    size_mb = out_path.stat().st_size / 1048576
    print("\n" + "=" * 60)
    print(f"打包完成：{out_path}")
    print(f"  appname   : {APPNAME}")
    print(f"  version   : {version}")
    print(f"  size      : {size_mb:.1f} MB")
    print(f"  sha256    : {sha256_file(out_path)}")
    print(f"  embedded  : image={'yes' if with_image else 'no'}  models={'yes' if with_models else 'no'}")
    print(f"  elapsed   : {time.time() - t0:.1f}s")
    print("=" * 60)
    print("安装：fnOS 应用中心 → 设置 → 手动安装 .fpk（详见 packaging/fnos/README.md）")


if __name__ == "__main__":
    main()
