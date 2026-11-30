#!/usr/bin/env python3
"""用 GitHub REST API 把当前仓库发布上去。

为什么不用 ``git push``
-----------------------
某些网络环境里 ``github.com`` 域名不可达（HTTPS 握手超时），但
``api.github.com`` 正常。这种情况下 ``git push`` 必失败，而 Git Data API
能完成同样的事：上传 blob → 建 tree → 建 commit → 更新 ref。
推到远端的仓库内容和本地 ``git log`` 完全一致。

用法
----
    export GITHUB_TOKEN=github_pat_xxx
    python3 scripts/publish.py --owner <你的账号> --repo ocrkit --private

    # 只看会推什么，不发请求
    python3 scripts/publish.py --owner <账号> --repo ocrkit --dry-run

    # 已经建好仓库，只想推代码
    python3 scripts/publish.py --owner <账号> --repo ocrkit --no-create

需要的 token 权限（fine-grained PAT）：
  · Administration: Read and write  —— 建仓库
  · Contents: Read and write        —— 推文件
经典 PAT 需要 ``repo`` scope。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

API = "https://api.github.com"
UA = "ocrkit-publish/1.0"


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


def tracked_files() -> list[tuple[str, bytes]]:
    """返回 [(仓库内路径, 内容)]，只含已提交的文件。"""
    out = git("ls-files", "-z")
    paths = [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]
    files = []
    for p in paths:
        files.append((p, git("show", f"HEAD:{p}")))
    return files


def api(method: str, path: str, token: str, payload: dict | None = None,
        ok: tuple[int, ...] = (200, 201, 204)) -> tuple[int, dict]:
    url = API + path
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", UA)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read()
            return r.status, (json.loads(body) if body.strip() else {})
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(body)
        except json.JSONDecodeError:
            return e.code, {"message": body[:400]}


def main() -> None:
    ap = argparse.ArgumentParser(description="用 GitHub API 发布当前仓库（绕开 git push）")
    ap.add_argument("--owner", required=True, help="GitHub 账号或组织名")
    ap.add_argument("--repo", required=True, help="仓库名")
    ap.add_argument("--token", default="", help="留空则读 GITHUB_TOKEN / GITHUB_PERSONAL_ACCESS_TOKEN")
    ap.add_argument("--private", action="store_true", default=True,
                    help="建私有仓库（默认）")
    ap.add_argument("--public", dest="private", action="store_false",
                    help="建公开仓库")
    ap.add_argument("--no-create", action="store_true", help="仓库已存在，跳过创建")
    ap.add_argument("--force", action="store_true",
                    help="用单条无父提交覆盖远端历史（改写历史，旧提交变 dangling）")
    ap.add_argument("--branch", default="main")
    ap.add_argument("--description", default="本地 OCR + 视觉模型双通道读图，纯本地推理")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划，不发请求")
    args = ap.parse_args()

    token = args.token or os.environ.get("GITHUB_TOKEN", "") or \
        os.environ.get("GITHUB_PERSONAL_ACCESS_TOKEN", "")
    if not token and not args.dry_run:
        sys.exit("缺少 token：设置 GITHUB_TOKEN 环境变量，或用 --token 传入。")

    files = tracked_files()
    total = sum(len(c) for _, c in files)
    print(f"==> 待发布 {len(files)} 个文件，{total / 1024:.1f} KB")
    if args.dry_run:
        for p, c in files:
            print(f"    {len(c):>8}  {p}")
        print(f"\n[dry-run] 将发布到 {args.owner}/{args.repo}"
              f"（{'私有' if args.private else '公开'}，分支 {args.branch}）")
        print("[dry-run] 未发送任何请求。")
        return

    repo_path = f"/repos/{args.owner}/{args.repo}"

    # ---------------------------------------------------------------- 建仓库
    status, body = api("GET", repo_path, token, ok=(200, 404))
    if status == 404:
        if args.no_create:
            sys.exit(f"仓库 {args.owner}/{args.repo} 不存在，且指定了 --no-create。")
        print(f"==> 创建仓库 {args.owner}/{args.repo}（{'私有' if args.private else '公开'}）")
        status, body = api("POST", "/user/repos", token, {
            "name": args.repo,
            "description": args.description,
            "private": args.private,
            "has_issues": True,
            "has_wiki": False,
            "auto_init": False,
        })
        if status not in (200, 201):
            sys.exit(f"建仓库失败 HTTP {status}: {body.get('message')}")
    elif status == 200:
        print(f"==> 仓库已存在：{body.get('html_url')}")
    else:
        sys.exit(f"读取仓库失败 HTTP {status}: {body.get('message')}")

    # ---------------------------------------------------------------- 已有历史则接在后面
    parent = None
    base_tree = None
    force_ref = bool(args.force)
    status, ref = api("GET", f"{repo_path}/git/ref/heads/{args.branch}", token, ok=(200, 404, 409))
    if status == 200:
        parent = ref["object"]["sha"]
        status, commit = api("GET", f"{repo_path}/git/commits/{parent}", token)
        if status == 200:
            base_tree = commit["tree"]["sha"]
        print(f"==> 接在已有提交 {parent[:8]} 之后")
    else:
        # 完全空的仓库上 Git Data API 一律 409 "Git Repository is empty"，
        # 必须先用 Contents API 落一个初始提交，之后才能用 blob/tree 批量推。
        seed_path, seed_content = files[0]
        print(f"==> 空仓库：用 Contents API 落初始提交（{seed_path}）")
        status, body = api("PUT", f"{repo_path}/contents/{seed_path}", token, {
            "message": "chore: initialize repository",
            "content": base64.b64encode(seed_content).decode(),
            "branch": args.branch,
        })
        if status not in (200, 201):
            sys.exit(f"初始化仓库失败 HTTP {status}: {body.get('message')}")
        parent = body["commit"]["sha"]
        status, commit = api("GET", f"{repo_path}/git/commits/{parent}", token)
        if status == 200:
            base_tree = commit["tree"]["sha"]
        force_ref = True

    if args.force and parent:
        # 改写历史：不接旧提交，也不复用旧 tree，远端分支直接指向单条干净提交。
        # 旧提交变成 dangling，从分支上不可达。
        print("==> --force：用单条干净提交覆盖远端历史（旧提交将不可达）")
        parent = None
        base_tree = None
        force_ref = True

    # ---------------------------------------------------------------- blob
    print("==> 上传文件")
    tree = []
    for p, content in files:
        status, body = api("POST", f"{repo_path}/git/blobs", token, {
            "content": base64.b64encode(content).decode(),
            "encoding": "base64",
        })
        if status not in (200, 201):
            sys.exit(f"上传 {p} 失败 HTTP {status}: {body.get('message')}")
        tree.append({"path": p, "mode": "100644", "type": "blob", "sha": body["sha"]})
        print(f"    ✓ {p}")

    # ---------------------------------------------------------------- tree / commit / ref
    tree_payload: dict = {"tree": tree}
    if base_tree:
        tree_payload["base_tree"] = base_tree
    status, tree_res = api("POST", f"{repo_path}/git/trees", token, tree_payload)
    if status not in (200, 201):
        sys.exit(f"建 tree 失败 HTTP {status}: {tree_res.get('message')}")

    message = git("log", "-1", "--pretty=%B").decode().strip()
    commit_payload: dict = {"message": message, "tree": tree_res["sha"]}
    if parent:
        commit_payload["parents"] = [parent]
    status, commit_res = api("POST", f"{repo_path}/git/commits", token, commit_payload)
    if status not in (200, 201):
        sys.exit(f"建 commit 失败 HTTP {status}: {commit_res.get('message')}")

    if parent:
        status, body = api("PATCH", f"{repo_path}/git/refs/heads/{args.branch}", token,
                           {"sha": commit_res["sha"], "force": False})
    elif force_ref:
        status, body = api("PATCH", f"{repo_path}/git/refs/heads/{args.branch}", token,
                           {"sha": commit_res["sha"], "force": True})
    else:
        status, body = api("POST", f"{repo_path}/git/refs", token,
                           {"ref": f"refs/heads/{args.branch}", "sha": commit_res["sha"]})
    if status not in (200, 201):
        sys.exit(f"更新分支失败 HTTP {status}: {body.get('message')}")

    print(f"\n✅ 已发布：https://github.com/{args.owner}/{args.repo}"
          f"  (commit {commit_res['sha'][:8]})")


if __name__ == "__main__":
    main()
