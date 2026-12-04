#!/usr/bin/env python3
"""从上游 (xbtlin/ai-berkshire) 按精准黑名单安全同步仓库更新。

设计原则：
1. 默认同步上游全部目录与文件，仅排除个人研究与本地定制路径（reports/、实盘记录/、README.md、.gitignore 与本地同步/安装脚本）。
2. 上游未来新增任意框架目录或根级配置文件时自动纳入同步，并给出明确提示，无需手动维护白名单。
3. 仅基于 Git 已跟踪文件清理上游已删除的非排除文件，绝不误删本地未跟踪产物（如 node_modules）。
4. 自动检测 .gitignore 与 reports/_index/config.json 通用规则变更并给出提示，但不覆盖本地文件。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REMOTE = "upstream"
DEFAULT_REF = "upstream/main"
DEFAULT_UPSTREAM_URL = "https://github.com/xbtlin/ai-berkshire.git"

# 黑名单目录前缀：这些目录下的所有文件均不同步、不覆盖、不删除
EXCLUDED_PREFIXES = (
    "reports/",
    "实盘记录/",
)

# 黑名单精确路径：本地索引入口、忽略规则与定制脚本，绝不被上游覆盖或删除
EXCLUDED_PATHS = {
    "README.md",
    ".gitignore",
    "scripts/sync-upstream.py",
    "scripts/sync-upstream.bat",
    "scripts/sync-upstream.sh",
    "scripts/install-antigravity-skills.bat",
    "scripts/install-antigravity-skills.sh",
}

CHUNK_SIZE = 50


def is_excluded(rel_path: str) -> bool:
    if rel_path in EXCLUDED_PATHS:
        return True
    if rel_path in ("reports", "实盘记录"):
        return True
    return any(rel_path.startswith(prefix) for prefix in EXCLUDED_PREFIXES)


def run_git(
    args: list[str],
    *,
    check: bool = True,
    capture_bytes: bool = False,
) -> subprocess.CompletedProcess:
    cmd = ["git", "-c", "core.quotepath=false", *args]
    return subprocess.run(
        cmd,
        cwd=ROOT,
        check=check,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=not capture_bytes,
        encoding=None if capture_bytes else "utf-8",
        errors=None if capture_bytes else "replace",
    )


def split_nul(raw: bytes) -> list[str]:
    return [os.fsdecode(item) for item in raw.split(b"\0") if item]


def chunks(items: list[str], size: int = CHUNK_SIZE) -> list[list[str]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def ensure_remote(remote: str, url: str, dry_run: bool) -> None:
    res = run_git(["remote", "get-url", remote], check=False)
    if res.returncode == 0:
        return
    if dry_run:
        raise RuntimeError(
            f"未检测到远端 '{remote}'，且处于 --dry-run 模式；请先运行: git remote add {remote} {url}"
        )
    print(f"[AI Berkshire] 未检测到 {remote} 远端，正在添加: {url}")
    run_git(["remote", "add", remote, url])


def verify_ref(ref: str) -> tuple[str, str, str]:
    res = run_git(
        ["log", "-n", "1", "--format=%h%x09%cs%x09%s", ref],
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        raise RuntimeError(f"无法读取上游引用 '{ref}'，请先执行 fetch 或检查 --ref 参数。")
    parts = res.stdout.strip().split("\t", 2)
    return (
        parts[0] if len(parts) > 0 else "",
        parts[1] if len(parts) > 1 else "",
        parts[2] if len(parts) > 2 else "",
    )


def get_dirty_files() -> list[str]:
    res = run_git(["status", "--porcelain", "-z"], capture_bytes=True)
    return split_nul(res.stdout)


def ls_tree_all(ref: str) -> set[str]:
    res = run_git(["ls-tree", "-r", "--name-only", "-z", ref], check=False, capture_bytes=True)
    if res.returncode != 0:
        return set()
    return {p for p in split_nul(res.stdout) if not is_excluded(p)}


def ls_tracked_all() -> set[str]:
    res = run_git(["ls-files", "-z"], check=False, capture_bytes=True)
    if res.returncode != 0:
        return set()
    return {p for p in split_nul(res.stdout) if not is_excluded(p)}


def file_differs_from_ref(ref: str, rel_paths: list[str]) -> tuple[list[str], list[str]]:
    """Return (added_paths, updated_paths) relative to current working tree."""
    added: list[str] = []
    existing: list[str] = []
    for p in rel_paths:
        if (ROOT / p).exists():
            existing.append(p)
        else:
            added.append(p)

    if not existing:
        return added, []

    tracked_set = set()
    for chunk in chunks(existing):
        res = run_git(["ls-files", "-z", "--", *chunk], check=False, capture_bytes=True)
        tracked_set.update(split_nul(res.stdout))

    tracked_existing = [p for p in existing if p in tracked_set]
    untracked_existing = [p for p in existing if p not in tracked_set]

    updated: list[str] = []
    for chunk in chunks(tracked_existing):
        res = run_git(["diff", "--ignore-cr-at-eol", "--numstat", "-z", ref, "--", *chunk], check=False, capture_bytes=True)
        for entry in split_nul(res.stdout):
            parts = entry.split("\t", 2)
            if len(parts) != 3:
                continue
            ins, dels, path = parts
            if ins == "0" and dels == "0":
                # 仅文件权限位差异（如 Windows 下的 100755 vs 100644），文件内容一致
                continue
            if ins == "-" and dels == "-":
                blob = run_git(["cat-file", "blob", f"{ref}:{path}"], check=False, capture_bytes=True)
                if blob.returncode == 0 and (ROOT / path).read_bytes() == blob.stdout:
                    continue
            updated.append(path)

    for p in untracked_existing:
        blob = run_git(["cat-file", "blob", f"{ref}:{p}"], check=False, capture_bytes=True)
        if blob.returncode != 0:
            continue
        local_bytes = (ROOT / p).read_bytes()
        if local_bytes != blob.stdout:
            updated.append(p)

    return sorted(added), sorted(updated)


def restore_from_ref(ref: str, paths: list[str]) -> None:
    for chunk in chunks(paths):
        run_git(["restore", f"--source={ref}", "--worktree", "--", *chunk])


def remove_paths_and_prune(paths: list[str]) -> None:
    for p in paths:
        target = ROOT / p
        if target.is_file() or target.is_symlink():
            target.unlink()
        parent = target.parent
        while parent != ROOT and parent.exists():
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent


def check_non_destructive_hints(ref: str) -> list[str]:
    hints: list[str] = []

    up_gitignore = run_git(["cat-file", "blob", f"{ref}:.gitignore"], check=False, capture_bytes=True)
    local_gitignore = ROOT / ".gitignore"
    if up_gitignore.returncode == 0 and local_gitignore.is_file():
        up_lines = {
            line.strip()
            for line in up_gitignore.stdout.decode("utf-8", "replace").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        local_lines = {
            line.strip()
            for line in local_gitignore.read_text(encoding="utf-8", errors="replace").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        new_rules = sorted(up_lines - local_lines)
        if new_rules:
            hints.append(
                f"上游 .gitignore 有本地未包含的规则（未自动覆盖）: {', '.join(new_rules[:5])}"
                + (f" 等共 {len(new_rules)} 条" if len(new_rules) > 5 else "")
            )

    up_cfg = run_git(["cat-file", "blob", f"{ref}:reports/_index/config.json"], check=False, capture_bytes=True)
    local_cfg = ROOT / "reports" / "_index" / "config.json"
    if up_cfg.returncode == 0 and local_cfg.is_file():
        try:
            up_json = json.loads(up_cfg.stdout.decode("utf-8"))
            local_json = json.loads(local_cfg.read_text(encoding="utf-8"))
            for key in ("drafts", "skip_dirs", "skip_files"):
                if up_json.get(key) != local_json.get(key):
                    hints.append(
                        f"上游 reports/_index/config.json 的 '{key}' 规则有更新（已保护未覆盖，可按需手动合并）。"
                    )
        except Exception:
            pass

    return hints


def sync_antigravity_project_skills() -> int:
    dest = ROOT / ".agents" / "skills"
    src_root = ROOT / "codex-skills"
    if not dest.is_dir() or not src_root.is_dir():
        return 0

    src_dirs = {d.name: d for d in src_root.iterdir() if d.is_dir()}
    for existing in list(dest.iterdir()):
        if existing.is_dir() and existing.name not in src_dirs:
            shutil.rmtree(existing)

    for name, src_dir in sorted(src_dirs.items()):
        target = dest / name
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(src_dir, target)

    return len(src_dirs)


def run_post_sync_hooks() -> None:
    codex_skills_script = ROOT / "scripts" / "sync-codex-skills.py"
    if codex_skills_script.is_file():
        print("[AI Berkshire] 正在校验并同步 Codex skills...")
        subprocess.run([sys.executable, str(codex_skills_script)], cwd=ROOT, check=True)

    codex_prompts_script = ROOT / "scripts" / "sync-codex-prompts.py"
    if codex_prompts_script.is_file():
        print("[AI Berkshire] 正在校验并同步 Codex prompts...")
        subprocess.run([sys.executable, str(codex_prompts_script)], cwd=ROOT, check=True)

    synced_count = sync_antigravity_project_skills()
    if synced_count > 0:
        print(f"[AI Berkshire] 已同步 {synced_count} 个 Antigravity 项目技能到 .agents/skills/。")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="按精准黑名单从上游 xbtlin/ai-berkshire 同步更新，排除 reports/、实盘记录/、README.md、.gitignore 与本地定制脚本。"
    )
    parser.add_argument("--dry-run", action="store_true", help="仅预览变更、清理与新增顶层目录提示，不修改任何文件")
    parser.add_argument("--force", action="store_true", help="跳过工作区干净检查，强制覆盖非黑名单文件")
    parser.add_argument("--no-fetch", action="store_true", help="跳过 git fetch，直接使用本地已有的 upstream 引用")
    parser.add_argument("--ref", default=DEFAULT_REF, help=f"上游目标引用（默认: {DEFAULT_REF}）")
    parser.add_argument("--remote", default=DEFAULT_REMOTE, help=f"上游 remote 名称（默认: {DEFAULT_REMOTE}）")
    parser.add_argument(
        "--upstream-url",
        default=DEFAULT_UPSTREAM_URL,
        help=f"缺失 remote 时的自动添加地址（默认: {DEFAULT_UPSTREAM_URL}）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if not args.dry_run and not args.force:
        dirty = get_dirty_files()
        if dirty:
            print("[ERROR] 当前工作区存在未提交或未跟踪的改动，已中止同步以避免覆盖本地修改。", file=sys.stderr)
            for item in dirty[:15]:
                print(f"  - {item}", file=sys.stderr)
            if len(dirty) > 15:
                print(f"  ... 等共 {len(dirty)} 项", file=sys.stderr)
            print("请先 commit / stash 本地改动，或传入 --force 跳过检查（建议先运行 --dry-run 预览）。", file=sys.stderr)
            return 1

    try:
        ensure_remote(args.remote, args.upstream_url, dry_run=args.dry_run)
        if not args.no_fetch:
            print(f"[AI Berkshire] 正在从 {args.remote} 拉取更新...")
            run_git(["fetch", args.remote, "--prune"])
        short_sha, commit_date, subject = verify_ref(args.ref)
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        err = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) and exc.stderr else str(exc)
        print(f"[ERROR] {err}", file=sys.stderr)
        return 1

    print(f"[AI Berkshire] 目标上游基准: {args.ref} ({short_sha} | {commit_date} | {subject})")
    if args.dry_run:
        print("[AI Berkshire] 当前为 --dry-run 预览模式，不会写入或删除任何文件。")

    upstream_files = ls_tree_all(args.ref)
    local_tracked = ls_tracked_all()

    to_delete = sorted(local_tracked - upstream_files)
    added, updated = file_differs_from_ref(args.ref, sorted(upstream_files))

    upstream_top = {p.split("/", 1)[0] for p in upstream_files}
    local_top = {p.split("/", 1)[0] for p in local_tracked}
    new_toplevel = sorted(upstream_top - local_top)

    if not args.dry_run:
        to_restore = sorted(set(added) | set(updated))
        if to_restore:
            restore_from_ref(args.ref, to_restore)
        if to_delete:
            remove_paths_and_prune(to_delete)

    hints = check_non_destructive_hints(args.ref)

    if not args.dry_run and (added or updated or to_delete):
        try:
            run_post_sync_hooks()
        except subprocess.CalledProcessError as exc:
            print(f"[ERROR] 同步后校验脚本执行失败: {exc}", file=sys.stderr)
            return 1

    print("")
    print("========================================================")
    mode_label = "预览结果 (dry-run)" if args.dry_run else "同步完成"
    print(f"[AI Berkshire] {mode_label}: 新增 {len(added)} 项 | 更新 {len(updated)} 项 | 清理 {len(to_delete)} 项")
    print("同步模式: 精准黑名单（已排除 reports/、实盘记录/、README.md、.gitignore 及本地定制脚本）")
    print("========================================================")

    for label, items in (("新增", added), ("更新", updated), ("清理", to_delete)):
        if items:
            preview = items[:15]
            print(f"\n[{label}] ({len(items)}):")
            for item in preview:
                print(f"  - {item}")
            if len(items) > len(preview):
                print(f"  ... 其余 {len(items) - len(preview)} 项省略")

    if new_toplevel:
        print("\n[提示] 本次同步包含上游新增顶层目录/文件（如需排除，请加入 scripts/sync-upstream.py 的 EXCLUDED_PREFIXES / EXCLUDED_PATHS）：")
        for name in new_toplevel:
            print(f"  - {name}")

    if hints:
        print("\n[提示] 非破坏性检查发现以下上游规则变化：")
        for h in hints:
            print(f"  - {h}")

    if not args.dry_run:
        status = run_git(["status", "-s"])
        if status.stdout.strip():
            print("\n[git status -s]")
            print(status.stdout.rstrip())
            print("\n请检查变更后手动执行 git add & git commit 提交本次上游同步。")
        else:
            print("\n当前仓库已与上游保持一致，工作区无变更。")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
