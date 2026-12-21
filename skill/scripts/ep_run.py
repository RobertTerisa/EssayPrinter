#!/usr/bin/env python3
"""ep_run.py -- EssayPrinter 调用适配层（零侵入引擎）。

用法：
    python ep_run.py [--engine ENGINE_ROOT] [--job JOB_DIR] -- <ep 子命令> [原样参数]

例：
    python ep_run.py --engine <ENGINE_ROOT> -- build \
        --workspace-config <JOB>/ws.json --name <名字>

职责：
 1. 定位并校验 ENGINE_ROOT（不写死本机路径）
 2. 校验子命令在当前引擎上存在（旧版本不会被误判成"用法错误"）
 3. 给子进程注入 PYTHONUTF8=1 / PYTHONIOENCODING=utf-8 / PYTHONPATH，并把
    安装器托管在 <root>\bin 的 Typst 放到 PATH 最前（引擎本身只认 PATH 上的 typst）
 4. 需要时用现有 `workspace --name` 解析 build_dir
 5. 只采信"本次运行写出"的 report.json（按 mtime 判定，避免读到陈旧报告）
 6. 归一化退出码：引擎原码透传，另加 4 = 调用失败

退出码：0 成功 / 1 内容错误 / 2 成功有 warn / 3 环境错误 /
        4 引擎调用失败（无结构化结果）/ 5 用法错误
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

PASS_THROUGH = {0, 2, 3, 5}
REQUIRED_FILES = (
    "ep/cli.py",
    "schema/ast.schema.json",
    "themes/article-annotated.typ",
    "themes/article-annotated.tokens.json",
)
FORBIDDEN_KEYS = ("--json-out", "--job-dir", "--state-dir")  # 引擎没有这些参数，别让模型乱试


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _sha256(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    except OSError:
        return None


def managed_typst(engine: Path) -> Path | None:
    """安装器把随包部署的 Typst 放在 <root>/bin，engine 位于 <root>/engine。"""
    candidate = engine.parent / "bin" / ("typst.exe" if os.name == "nt" else "typst")
    return candidate if candidate.is_file() else None


def find_engine(explicit: str | None) -> Path | None:
    """按序探测引擎根：显式参数 -> 环境变量 -> skill 位置 -> 从 cwd 向上。"""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.environ.get("ESSAYPRINTER_HOME")
    if env:
        candidates.append(Path(env))
    here = Path(__file__).resolve()
    candidates.extend([here.parent, *here.parents])
    cwd = Path.cwd().resolve()
    candidates.extend([cwd, *cwd.parents])
    seen: set[str] = set()
    for cand in candidates:
        try:
            root = cand.resolve()
        except OSError:
            continue
        key = str(root).lower()
        if key in seen:
            continue
        seen.add(key)
        if all((root / rel).is_file() for rel in REQUIRED_FILES) and (root / "ep" / "cli.py").is_file():
            return root
    return None


def version_snapshot(engine: Path) -> dict:
    """只读地记录契约版本，供复现性溯源。"""
    snap: dict = {}
    init = _read(engine / "ep" / "__init__.py")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', init)
    snap["ep_version"] = m.group(1) if m else None
    schema_file = engine / "schema" / "ast.schema.json"
    try:
        schema = json.loads(_read(schema_file))
        snap["ast_schema"] = schema.get("$id")
    except (json.JSONDecodeError, AttributeError):
        snap["ast_schema"] = None
    snap["ast_schema_sha256"] = _sha256(schema_file)
    try:
        tokens = json.loads(_read(engine / "themes" / "article-annotated.tokens.json"))
        snap["tokens_version"] = tokens.get("version")
    except json.JSONDecodeError:
        snap["tokens_version"] = None
    try:
        typst = shutil.which("typst", path=child_env(engine).get("PATH"))
        if typst:
            out = subprocess.run([typst, "--version"], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=10)
            snap["typst"] = (out.stdout or "").strip() or None
        else:
            snap["typst"] = None
    except Exception:
        snap["typst"] = None
    return snap


def child_env(engine: Path) -> dict:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(engine) + (os.pathsep + env["PYTHONPATH"]
                                       if env.get("PYTHONPATH") else "")
    managed = managed_typst(engine)
    if managed is not None:
        env["PATH"] = str(managed.parent) + os.pathsep + env.get("PATH", "")
    return env


def run_ep(engine: Path, args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "ep.cli", *args],
                          cwd=str(engine), env=child_env(engine),
                          capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def resolve_build_dir(engine: Path, args: list[str]) -> Path | None:
    if "--workspace-config" not in args or "--name" not in args:
        return None
    cfg = args[args.index("--workspace-config") + 1]
    name = args[args.index("--name") + 1]
    proc = run_ep(engine, ["workspace", "--workspace-config", cfg, "--name", name])
    if proc.returncode != 0:
        return None
    try:
        return Path(json.loads(proc.stdout)["build_dir"])
    except (json.JSONDecodeError, KeyError, TypeError):
        return None


def fresh_report(build_dir: Path | None, started_ns: int) -> dict | None:
    if build_dir is None:
        return None
    path = build_dir / "report.json"
    try:
        if path.stat().st_mtime_ns < started_ns:
            return None                      # 本轮的构建没有写出报告
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("schema") != "essayprinter/report@1":
        return None
    return data


def write_journal(path: Path, payload: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ep_run", add_help=True)
    parser.add_argument("--engine", default=None, help="引擎根目录；省略则自动探测")
    parser.add_argument("--job", default=None, help="journal 输出目录（可选）")
    parser.add_argument("rest", nargs=argparse.REMAINDER)
    ns = parser.parse_args(argv)

    rest = list(ns.rest)
    if rest and rest[0] == "--":
        rest = rest[1:]
    if not rest:
        print(json.dumps({"code": 5, "reason": "没有给出 ep 子命令"}, ensure_ascii=True))
        return 5
    for bad in FORBIDDEN_KEYS:
        if bad in rest:
            print(json.dumps({"code": 4,
                              "reason": f"引擎不支持 {bad}；本适配层也不允许猜测参数"},
                             ensure_ascii=True))
            return 4

    engine = find_engine(ns.engine)
    if engine is None:
        print(json.dumps({"code": 4,
                          "reason": "未找到 EssayPrinter 引擎；请用 --engine 或设置 ESSAYPRINTER_HOME"},
                         ensure_ascii=True))
        return 4
    if not (engine / "fonts").is_dir():
        print("[ep_run] 警告：引擎下没有 fonts/，引擎会静默回退系统字体", file=sys.stderr)

    sub = rest[0]
    probe = run_ep(engine, [sub, "--help"])
    if probe.returncode != 0:
        print(json.dumps({"code": 4,
                          "reason": f"当前引擎不支持子命令 {sub!r}（版本不匹配？）"},
                         ensure_ascii=True))
        return 4

    build_dir = resolve_build_dir(engine, rest) if sub == "build" else None
    started = time.time_ns()
    proc = run_ep(engine, rest)
    report = fresh_report(build_dir, started) if sub == "build" else None

    if report is not None:
        code = int(report.get("exit_code", 1))
        if report.get("ok") and proc.returncode not in PASS_THROUGH:
            code = 0                    # 已发布但收尾打印崩溃：以 report 为准
    elif proc.returncode in PASS_THROUGH:
        code = proc.returncode
    else:
        code = 4                        # 没有结构化结果 = 引擎调用失败

    result = {
        "code": code,
        "raw_exit": proc.returncode,
        "engine": str(engine),
        "fresh_report": report is not None,
        "ok": None if report is None else bool(report.get("ok")),
        "published_path": None if report is None else report.get("published_path"),
        "pages": None if report is None else report.get("pages"),
        "report_path": None if build_dir is None else str(build_dir / "report.json"),
        "versions": version_snapshot(engine),
    }
    print(json.dumps(result, ensure_ascii=True))

    job = Path(ns.job) if ns.job else (build_dir if build_dir else None)
    if job is not None:
        write_journal(job / "last-run.json", {
            **result,
            "argv": rest,
            "stdout_tail": (proc.stdout or "")[-4000:],
            "stderr_tail": (proc.stderr or "")[-4000:],
            "report": report,
        })
    return code


if __name__ == "__main__":
    raise SystemExit(main())
