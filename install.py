#!/usr/bin/env python3
"""EssayPrinter 一键安装器（Windows x64，Python 3.12+）。

用法（在解压后的发行目录里执行）：
    py -3 install.py
    python install.py

默认把运行时安装到 %LOCALAPPDATA%\\EssayPrinter，并把渲染好的 skill 注册到：
    %USERPROFILE%\\.agents\\skills\\essayprinter   （DSH / Codex）
    %USERPROFILE%\\.claude\\skills\\essayprinter   （检测到 Claude Code 时）

只使用标准库；不改 ep/ 源码，不需要管理员权限，不改全局 PATH。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

APP_NAME = "EssayPrinter"
STATE_SCHEMA = "essayprinter/install@1"
SKILL_MARKER = ".essayprinter-managed.json"
MIN_PY = (3, 12)
MIN_TYPST = (0, 15, 1)
MIN_TYPST_TEXT = "0.15.1"
PINNED_TYPST = "0.15.1"
# GitHub release API: assets[typst-x86_64-pc-windows-msvc.zip].digest（2026-12-21 核对）
TYPST_SHA256 = "19ce3551153c2fe7ee9fa2f95208310c8f4d3209fedb699e0333faf8913f6736"
TYPST_URL = (
    "https://github.com/typst/typst/releases/download/"
    f"v{PINNED_TYPST}/typst-x86_64-pc-windows-msvc.zip"
)
TSINGHUA_PYPI_INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple"
OFFICIAL_PYPI_INDEX = "https://pypi.org/simple"
ENGINE_DIRS = ("ep", "schema", "themes", "fonts", "licenses")
ENGINE_FILES = ("requirements.txt",)
REQUIRED_FILES = (
    "ep/cli.py",
    "ep/workspace.py",
    "schema/ast.schema.json",
    "themes/article-annotated.typ",
    "themes/article-annotated.tokens.json",
    "requirements.txt",
)
SELFTEST_DOC = {
    "schema": "essayprinter/ast@1",
    "meta": {"title": "EssayPrinter install self-check"},
    "blocks": [
        {"type": "h", "level": 1, "text": "Install self-check", "id": "h1"},
        {"type": "p", "runs": [{"t": "EssayPrinter installation self-check."}]},
    ],
}


class InstallError(RuntimeError):
    pass


def info(message: str) -> None:
    print(f"[EssayPrinter] {message}", flush=True)


def run(cmd: list[str], *, cwd: Path | None = None, env: dict | None = None,
        capture: bool = False, check: bool = True) -> subprocess.CompletedProcess:
    kwargs: dict = {"cwd": str(cwd) if cwd else None, "env": env}
    if capture:
        kwargs.update(capture_output=True, text=True, encoding="utf-8", errors="replace")
    proc = subprocess.run(cmd, **kwargs)
    if check and proc.returncode != 0:
        detail = ""
        if capture:
            detail = ((proc.stdout or "") + "\n" + (proc.stderr or ""))[-2000:]
        raise InstallError(f"命令失败（exit {proc.returncode}）：{cmd[0]}\n{detail}".rstrip())
    return proc


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def windows_slash(path: Path) -> str:
    return path.resolve().as_posix()


def remove_path(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.exists() or path.is_symlink():
        path.unlink()


def default_root() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / APP_NAME


def source_root() -> Path:
    return Path(__file__).resolve().parent


def require_platform() -> None:
    if os.name != "nt" or sys.platform != "win32":
        raise InstallError("当前发行版只支持 Windows。")
    if sys.version_info[:2] < MIN_PY:
        raise InstallError(f"需要 Python {MIN_PY[0]}.{MIN_PY[1]}+（当前 {sys.version.split()[0]}）。")
    if platform.machine().lower() not in {"amd64", "x86_64"} or sys.maxsize <= 2**32:
        raise InstallError("当前发行版只支持 Windows x64（AMD64）。")


def validate_source(src: Path) -> None:
    missing = [rel for rel in REQUIRED_FILES if not (src / rel).is_file()]
    missing += [f"{name}/" for name in ENGINE_DIRS if not (src / name).is_dir()]
    for rel in ("skill/SKILL.md.tmpl", "skill/scripts/ep_run.py"):
        if not (src / rel).is_file():
            missing.append(rel)
    if missing:
        raise InstallError("发行目录不完整，缺少：" + ", ".join(missing))


def replace_dir(staged: Path, target: Path) -> None:
    old = target.with_name(target.name + ".old")
    remove_path(old)
    if target.exists():
        target.rename(old)
    try:
        staged.rename(target)
    except Exception:
        if old.exists() and not target.exists():
            old.rename(target)
        raise
    remove_path(old)


def install_engine(src: Path, root: Path) -> Path:
    engine = root / "engine"
    staged = root / "engine.new"
    remove_path(staged)
    staged.mkdir(parents=True)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    for name in ENGINE_DIRS:
        shutil.copytree(src / name, staged / name, ignore=ignore)
    for name in ENGINE_FILES:
        shutil.copy2(src / name, staged / name)
    missing = [rel for rel in REQUIRED_FILES if not (staged / rel).is_file()]
    if missing:
        remove_path(staged)
        raise InstallError("复制后的引擎不完整：" + ", ".join(missing))
    replace_dir(staged, engine)
    info(f"引擎已安装：{engine}")
    return engine


def venv_python(root: Path) -> Path:
    return root / "venv" / "Scripts" / "python.exe"


def pip_index_url() -> str:
    """默认用清华 TUNA 镜像；环境变量可覆盖，设为官方 PyPI 即不再回退。"""
    for key in ("ESSAYPRINTER_PIP_INDEX_URL", "PIP_INDEX_URL"):
        value = os.environ.get(key, "").strip()
        if value:
            return value
    return TSINGHUA_PYPI_INDEX


def pip_install(py: Path, requirements: Path) -> None:
    index = pip_index_url()
    base = [str(py), "-m", "pip", "install", "--disable-pip-version-check", "--no-input"]
    info(f"安装 Python 依赖（pip，需要联网；索引：{index}）...")
    proc = run([*base, "--index-url", index, "-r", str(requirements)], check=False)
    if proc.returncode == 0:
        return
    if index.rstrip("/").lower() != OFFICIAL_PYPI_INDEX:
        info(f"索引 {index} 安装失败（exit {proc.returncode}），回退到官方 PyPI 重试...")
        run([*base, "--index-url", OFFICIAL_PYPI_INDEX, "-r", str(requirements)])
        return
    raise InstallError(f"pip 安装失败（exit {proc.returncode}）；请检查网络或 pip 索引配置。")


def ensure_runtime(root: Path, engine: Path, force: bool) -> Path:
    venv_dir = root / "venv"
    py = venv_python(root)
    if force:
        remove_path(venv_dir)
    if not py.is_file():
        info("创建隔离 Python 环境（venv）...")
        remove_path(venv_dir)
        run([sys.executable, "-m", "venv", str(venv_dir)])
    requirements = engine / "requirements.txt"
    stamp = venv_dir / ".essayprinter-requirements.sha256"
    wanted = sha256_file(requirements)
    done = stamp.read_text(encoding="utf-8").strip() if stamp.is_file() else ""
    if force or done != wanted:
        pip_install(py, requirements)
        stamp.write_text(wanted + "\n", encoding="utf-8")
    else:
        info("Python 依赖未变化，跳过 pip。")
    check = run(
        [str(py), "-c",
         "import pypdf, PIL, numpy, jsonschema, all2md; print('deps-ok')"],
        capture=True, check=False,
    )
    if check.returncode != 0:
        raise InstallError("依赖校验失败，请加 --force 重装运行时。\n"
                           + ((check.stdout or "") + (check.stderr or ""))[-1500:])
    return py


def parse_version(text: str) -> tuple[int, int, int] | None:
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(part) for part in match.groups()) if match else None


def typst_version(exe: Path) -> tuple[tuple[int, int, int] | None, str]:
    try:
        proc = run([str(exe), "--version"], capture=True, check=False)
    except OSError:
        return None, ""
    text = ((proc.stdout or "") + " " + (proc.stderr or "")).strip()
    version = parse_version(text) if proc.returncode == 0 else None
    return version, text


def ensure_typst(root: Path, explicit: str | None, force: bool) -> tuple[Path, str]:
    bindir = root / "bin"
    managed = bindir / "typst.exe"
    bindir.mkdir(parents=True, exist_ok=True)
    if explicit:
        candidate = Path(explicit).expanduser().resolve()
        version, text = typst_version(candidate)
        if not candidate.is_file() or version is None or version < MIN_TYPST:
            raise InstallError(f"--typst 无效或低于 {MIN_TYPST_TEXT}：{candidate} {text!r}")
        if candidate != managed.resolve():
            shutil.copy2(candidate, managed)
        info(f"使用指定 Typst：{managed}（{text}）")
        return managed, text
    candidates: list[Path] = []
    if managed.is_file():
        candidates.append(managed)
    on_path = shutil.which("typst")
    if on_path:
        candidates.append(Path(on_path))
    for candidate in candidates:
        if candidate.is_file():
            version, text = typst_version(candidate)
            if version is not None and version >= MIN_TYPST:
                if candidate != managed and managed.exists():
                    # 失效的托管副本不能遮住可用的 PATH Typst（适配层优先走 <root>\bin）。
                    remove_path(managed)
                info(f"使用已有 Typst：{candidate}（{text}）")
                return candidate, text
            info(f"忽略不可用或过旧的 Typst：{candidate}（{text or '无法执行'}）")
    if force:
        remove_path(managed)
    info(f"下载 Typst {PINNED_TYPST}（约 22 MB）：{TYPST_URL}")
    archive = root / "typst-download.zip"
    download = bindir / "typst.download.exe"
    remove_path(download)
    try:
        request = urllib.request.Request(TYPST_URL, headers={"User-Agent": "EssayPrinter-installer"})
        with urllib.request.urlopen(request, timeout=120) as response, archive.open("wb") as handle:
            shutil.copyfileobj(response, handle)
        actual = sha256_file(archive)
        if actual.lower() != TYPST_SHA256.lower():
            raise InstallError(f"Typst 发行包 SHA-256 不匹配：{actual}")
        with zipfile.ZipFile(archive) as bundle:
            names = [name for name in bundle.namelist()
                     if name.lower().endswith("typst.exe") and not name.endswith("/")]
            if not names:
                raise InstallError("Typst 压缩包内没有 typst.exe。")
            with bundle.open(names[0]) as source, download.open("wb") as target:
                shutil.copyfileobj(source, target)
    except InstallError:
        raise
    except Exception as exc:
        raise InstallError(f"下载/解压 Typst 失败：{exc}；可改用 --typst <本机 typst.exe>。") from exc
    finally:
        remove_path(archive)
    version, text = typst_version(download)
    if version != tuple(int(part) for part in PINNED_TYPST.split(".")):
        remove_path(download)
        raise InstallError(f"下载到的 Typst 版本不是 {PINNED_TYPST}：{text!r}")
    remove_path(managed)
    download.rename(managed)
    info(f"Typst 已安装：{managed}（{text}）")
    return managed, text


def render_skill(src: Path, root: Path, py: Path, engine: Path) -> str:
    template = (src / "skill" / "SKILL.md.tmpl").read_text(encoding="utf-8")
    values = {
        "EP_PYTHON": '"' + windows_slash(py) + '"',
        "EP_RUN": '"' + windows_slash(root / "skill" / "scripts" / "ep_run.py") + '"',
        "EP_ENGINE": '"' + windows_slash(engine) + '"',
    }
    for key, value in values.items():
        template = template.replace("{{" + key + "}}", value)
    if "{{" in template:
        raise InstallError("SKILL.md.tmpl 中还有未替换的占位符。")
    return template


def install_skill(src: Path, root: Path, py: Path, engine: Path) -> Path:
    skill_dir = root / "skill"
    staged = root / "skill.new"
    remove_path(staged)
    (staged / "scripts").mkdir(parents=True)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    shutil.copytree(src / "skill" / "scripts", staged / "scripts", ignore=ignore,
                    dirs_exist_ok=True)
    (staged / "SKILL.md").write_text(render_skill(src, root, py, engine), encoding="utf-8")
    (staged / SKILL_MARKER).write_text(
        json.dumps({"schema": "essayprinter/skill@1", "installed_by": "install.py"}) + "\n",
        encoding="utf-8",
    )
    replace_dir(staged, skill_dir)
    info(f"skill 已渲染：{skill_dir / 'SKILL.md'}")
    return skill_dir


def harness_targets(choice: str) -> list[tuple[str, Path]]:
    home = Path.home()
    agents = ("DSH + Codex", home / ".agents" / "skills" / "essayprinter")
    claude = ("Claude Code", home / ".claude" / "skills" / "essayprinter")
    if choice == "agents":
        return [agents]
    if choice == "claude":
        return [claude]
    if choice == "all":
        return [agents, claude]
    if choice == "none":
        return []
    targets = [agents]
    if (home / ".claude").is_dir() or shutil.which("claude"):
        targets.append(claude)
    return targets


def register_skill(root: Path, targets: list[tuple[str, Path]], force: bool) -> list[str]:
    source = root / "skill"
    for label, target in targets:
        if target.exists() and not (target / SKILL_MARKER).is_file() and not force:
            raise InstallError(
                f"{target} 已存在且不是本安装器创建的；确认可覆盖后加 --force 重试。")
    registered: list[str] = []
    for label, target in targets:
        if target.exists():
            remove_path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, target)
        registered.append(f"{label}: {target}")
        info(f"已注册 skill → {target}  [{label}]")
    return registered


def read_ep_version(engine: Path) -> str | None:
    try:
        text = (engine / "ep" / "__init__.py").read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return match.group(1) if match else None


def selfcheck(root: Path, py: Path, engine: Path) -> dict:
    skill = root / "skill"
    info("运行安装自检（真实构建一篇最小文档）...")
    with tempfile.TemporaryDirectory(prefix="essayprinter-install-check-") as temp:
        work = Path(temp)
        article = work / "sources" / "InstallCheck"
        article.mkdir(parents=True)
        (article / "a.md").write_text("# Install self-check\n\nbody\n", encoding="utf-8")
        (article / "doc.json").write_text(
            json.dumps(SELFTEST_DOC, ensure_ascii=False, indent=2), encoding="utf-8")
        workspace = work / "ws.json"
        workspace.write_text(
            json.dumps({"version": 1, "source_dir": "sources", "output_dir": "output"}),
            encoding="utf-8",
        )
        argv = [str(py), str(skill / "scripts" / "ep_run.py"), "--engine", str(engine),
                "--", "build", "--workspace-config", str(workspace), "--name", "InstallCheck"]
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        proc = run(argv, cwd=work, env=env, capture=True, check=False)
        lines = [line for line in (proc.stdout or "").splitlines() if line.strip()]
        result = None
        if lines:
            try:
                result = json.loads(lines[-1])
            except json.JSONDecodeError:
                result = None
        if (proc.returncode != 0 or not isinstance(result, dict)
                or result.get("code") != 0 or result.get("ok") is not True):
            raise InstallError(
                "安装自检失败。\nstdout:\n" + (proc.stdout or "")[-2000:]
                + "\nstderr:\n" + (proc.stderr or "")[-2000:])
        published = result.get("published_path")
        if not published:
            raise InstallError("安装自检返回结果里没有 published_path。")
        pdf = Path(published)
        if not pdf.is_absolute():
            pdf = work / pdf
        if not pdf.is_file():
            raise InstallError(f"安装自检声称已发布，但文件不存在：{pdf}")
        info(f"自检通过：{pdf}")
        return {"ok": True, "pages": result.get("pages")}


def write_state(root: Path, *, engine: Path, py: Path, typst: Path, typst_text: str,
                registered: list[str], selfcheck_result: dict) -> None:
    state = {
        "schema": STATE_SCHEMA,
        "installed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "install_root": str(root),
        "engine_root": str(engine),
        "venv_python": str(py),
        "typst": str(typst),
        "typst_version": typst_text,
        "ep_version": read_ep_version(engine),
        "requirements_sha256": sha256_file(engine / "requirements.txt"),
        "registered_skills": registered,
        "selfcheck": selfcheck_result,
    }
    (root / "install.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="EssayPrinter Windows 一键安装器")
    parser.add_argument("--root", default=None,
                        help="安装目录；默认 %%LOCALAPPDATA%%\\EssayPrinter")
    parser.add_argument("--harness", choices=("auto", "all", "agents", "claude", "none"),
                        default="auto",
                        help="注册到哪些 harness：auto=agents+(检测到 Claude Code 时)claude")
    parser.add_argument("--typst", default=None, help="已有 typst.exe 路径（离线/自定义）")
    parser.add_argument("--force", action="store_true",
                        help="重建 venv，并允许覆盖非本安装器创建的同名 skill 目录")
    ns = parser.parse_args(argv)
    try:
        require_platform()
        src = source_root()
        validate_source(src)
        root = Path(ns.root).expanduser().resolve() if ns.root else default_root()
        info(f"发行目录：{src}")
        info(f"安装目录：{root}")
        root.mkdir(parents=True, exist_ok=True)
        targets = harness_targets(ns.harness)
        for label, target in targets:
            if target.exists() and not (target / SKILL_MARKER).is_file() and not ns.force:
                raise InstallError(
                    f"{target} 已存在且不是本安装器创建的；确认可覆盖后加 --force 重试。")
        engine = install_engine(src, root)
        py = ensure_runtime(root, engine, ns.force)
        typst, typst_text = ensure_typst(root, ns.typst, ns.force)
        install_skill(src, root, py, engine)
        registered = register_skill(root, targets, ns.force)
        selfcheck_result = selfcheck(root, py, engine)
        write_state(root, engine=engine, py=py, typst=typst, typst_text=typst_text,
                    registered=registered, selfcheck_result=selfcheck_result)
        info("安装完成。")
        print(f"  Python : {py}")
        print(f"  Engine : {engine}")
        print(f"  Typst  : {typst} ({typst_text})")
        for line in registered:
            print(f"  Skill  : {line}")
        if not registered:
            print("  Skill  : 未注册（--harness none）")
        print(f"  状态   : {root / 'install.json'}")
        print("下一步：重开 harness 会话，让用户说“排版这篇文章”。")
        return 0
    except InstallError as exc:
        print(f"[EssayPrinter] 安装失败：{exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
