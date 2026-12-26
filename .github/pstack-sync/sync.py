"""Prepare a scoped three-way patch, then publish it for human review only."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

REPO = "Xan-WH1Te/pstack"
TARGET = "codex-quality"
BASE = "origin/" + TARGET
UPSTREAM = "upstream/main"
INITIAL = "21fd23b108e61ccfbc99f48a07a3168dbec8e052"
PIN = ".github/pstack-upstream"
NOTICE = ".github/pstack-conflicts.md"
SCOPES = ("pstack", "harness/pstack")
BOT = "github-actions[bot]"
EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
MARK = "<!-- pstack-sync:v1 -->"
PLAN = Path(os.environ.get("RUNNER_TEMP", tempfile.gettempdir())) / "pstack-plan.json"


def git(*args, data=None, env=None, binary=False):
    proc = subprocess.run(["git", *args], input=data, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env)
    if proc.returncode:
        raise RuntimeError(f"git {args[0]} failed: {proc.stderr.decode(errors='replace')[:500]}")
    return proc.stdout if binary else proc.stdout.decode().strip()


def oid(ref):
    return git("rev-parse", "--verify", ref + "^{commit}")


def changed(before, after, *paths):
    names = git("diff", "--no-renames", "--name-only", "-z", before, after,
                "--", *paths, binary=True)
    return [p.decode("utf8", "replace") for p in names.split(b"\0") if p]


def in_scope(name):
    return (name.startswith(("pstack/", "harness/pstack/"))
            and name.casefold().split("/")[:2] != ["pstack", "codex"])


def put(env, path, contents):
    blob = git("hash-object", "-w", "--stdin", data=contents)
    git("update-index", "--add", "--cacheinfo", "100644", blob, path, env=env)


def merge_tree(base, start, tip):
    """Keep local-only work. On conflict, open a diagnostic diff without advancing the pin."""
    files = changed(start, tip, *SCOPES)
    if not files:
        return None, []
    issues = [p for p in files if not in_scope(p)]
    for entry in git("ls-tree", "-rz", tip, "--", *SCOPES, binary=True).split(b"\0"):
        if entry and not entry.startswith((b"100644 ", b"100755 ")):
            issues.append(entry.split(b"\t", 1)[1].decode("utf8", "replace"))
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
        git("read-tree", base, env=env)
        if not issues:
            patch = git("diff", "--binary", "--full-index", "--no-renames",
                        start, tip, "--", *SCOPES, binary=True)
            try:
                git("apply", "--cached", "--3way", "--whitespace=nowarn", "-",
                    data=patch, env=env)
            except RuntimeError:
                conflicts = git("ls-files", "-u", "-z", env=env, binary=True)
                issues = sorted({x.split(b"\t", 1)[1].decode("utf8", "replace")
                                 for x in conflicts.split(b"\0") if x}) or files
        if issues:
            git("read-tree", base, env=env)
            text = ("# Manual pstack reconciliation required\n\nDo not merge this diagnostic. "
                    "The adapter and sync position are unchanged.\n\n"
                    f"Compare https://github.com/cursor/plugins/compare/{start}...{tip}\n\n"
                    + "\n".join("    " + ascii(f) for f in issues[:60]) + "\n")
            put(env, NOTICE, text.encode())
        else:
            put(env, PIN, (tip + "\n").encode())
        tree = git("write-tree", env=env)
        if any(p not in (PIN, NOTICE) and not in_scope(p) for p in changed(base, tree)):
            raise RuntimeError("Change escaped the pstack scope")
        return tree, issues


def verify(tree):
    """Use the protected adapter's regression suite, never upstream test scripts."""
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp) / "candidate"
        project.mkdir()
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
        git("read-tree", tree, env=env)
        git("checkout-index", "--all", "--prefix=" + project.as_posix() + "/", env=env)
        try:
            proc = subprocess.run([sys.executable, "-E", "-s", "-B",
                                   "pstack/codex/test_install.py", "-v"],
                                  cwd=project, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  timeout=180)
        except subprocess.TimeoutExpired:
            return "timeout"
        # Escape output from the candidate so it cannot issue Actions commands.
        for line in proc.stdout.decode(errors="replace").splitlines()[:40]:
            print("adapter | " + ascii(line))
        return "passed" if proc.returncode == 0 else "failed"


def make_plan(base, start, tip):
    tree, issues = merge_tree(base, start, tip)
    check = "conflict" if issues else verify(tree or base)
    files = changed(start, tip, *SCOPES)
    return dict(base=base, start=start, tip=tip, tree=tree, check=check,
                count=len(files), conflicts=len(issues),
                skills=sorted({p.split("/")[2] for p in files if p.startswith("pstack/skills/")}),
                playbooks=sum(p.startswith("pstack/skills/poteto-mode/playbooks/") for p in files))


def smoke_plans(base):
    # Only add an inert HTML comment on a temporary branch. Never move the real pin.
    for n in (1, 2):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
            git("read-tree", base, env=env)
            path = "pstack/README.md"
            put(env, path, git("show", base + ":" + path, binary=True)
                + f"\n<!-- pstack temporary PR check {n} -->\n".encode())
            tree = git("write-tree", env=env)
            if n == 1 and verify(tree) != "passed":
                raise RuntimeError("Adapter baseline failed")
            yield dict(base=base, start=base, tip=base, tree=tree, count=1,
                       skills=[], playbooks=0, conflicts=0, check="passed" if n == 1 else "simulated")


def prepare(smoke):
    base = oid(BASE)
    if smoke:
        plans = list(smoke_plans(base))
    else:
        start = git("show", base + ":" + PIN) if git("ls-tree", base, "--", PIN) else INITIAL
        if not re.fullmatch("[0-9a-f]{40}", start):
            raise RuntimeError("Invalid pstack upstream pin")
        git("merge-base", "--is-ancestor", start, UPSTREAM)
        tip = git("rev-list", "-1", UPSTREAM, "--", *SCOPES)
        if not changed(start, UPSTREAM, *SCOPES):
            tip = start
        plans = [make_plan(base, start, tip)]
    PLAN.write_text(json.dumps(plans), encoding="utf8")


def api(path, method="GET", **params):
    args = ["gh", "api", "--method", method, "repos/" + REPO + path]
    if params:
        args.extend(["--input", "-"])
    out = subprocess.check_output(args, input=json.dumps(params).encode() if params else None)
    return json.loads(out) if out.strip() else None


def draft_state(pr, draft):
    if pr["draft"] != draft:
        action = "convertPullRequestToDraft" if draft else "markPullRequestReadyForReview"
        query = ("mutation($id:ID!){"+action+"(input:{pullRequestId:$id})"
                 "{pullRequest{isDraft}}}")
        subprocess.run(["gh", "api", "graphql", "-f", "query="+query,
                        "-f", "id="+pr["node_id"]], check=True)


def pull(branch, state="open"):
    owner = REPO.split("/")[0]
    pulls = api(f"/pulls?state={state}&head={owner}:{branch}&base={TARGET}&per_page=1")
    if not pulls:
        return None
    pr = pulls[0]
    if (pr["head"]["repo"]["full_name"] != REPO or pr["user"]["login"] != BOT
            or not (pr.get("body") or "").startswith(MARK) or pr.get("auto_merge")):
        raise RuntimeError("Expected a bot-owned PR with auto-merge off. Inspect manually.")
    return pr


def remote(branch):
    ref = "refs/heads/" + branch
    value = git("ls-remote", "--heads", "origin", ref)
    return value.split()[0] if value else None


def confirm(number, branch, expected, draft):
    """GitHub can briefly serve the old head SHA after a successful push."""
    for delay in (0, 1, 2, 4, 8, 15):
        if delay:
            time.sleep(delay)
        pr = api(f"/pulls/{number}")
        if (pr["state"] != "open" or pr.get("auto_merge") or
                pr["base"]["ref"] != TARGET or pr["head"]["ref"] != branch or
                pr["head"]["repo"]["full_name"] != REPO):
            raise RuntimeError("PR state or target changed during publication")
        if pr["head"]["sha"] == expected and pr["draft"] == draft:
            if remote(branch) != expected:
                raise RuntimeError("Branch changed during publication")
            return pr
        print(f"Waiting for PR #{number}: {pr['head']['sha'][:10]} -> {expected[:10]}, "
              f"draft={pr['draft']} -> {draft}", flush=True)
    raise RuntimeError(f"PR #{number} did not converge to the tested revision")


def summary(text):
    print(text, flush=True)
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as f:
            f.write(text + "\n\n")


def describe(plan, smoke):
    check = plan["check"]
    status = {"passed":"离线回归通过", "conflict":"冲突或受保护路径变动，只有诊断信息，禁止合并",
              "failed":"离线测试失败", "timeout":"离线测试超时", "simulated":"模拟异常，测试结束后关闭"}[check]
    prefix = "[TEST] 临时演练，请勿合并" if smoke else "同步上游 pstack"
    title = f"{prefix} · {plan['tip'][:10]} · {status}"
    url = f"https://github.com/{REPO}/actions/runs/" + os.environ["GITHUB_RUN_ID"]
    details = "仅用于验证 PR 流程，无需合并。" if smoke else (
        f"[上游差异](https://github.com/cursor/plugins/compare/{plan['start']}...{plan['tip']})"
        "（比较页也包含无关插件，实际范围见本 PR 的 Files changed）")
    names = ", ".join(n for n in plan["skills"] if re.fullmatch("[a-z0-9-]+", n))[:900]
    body = (f"{MARK}\n## {status}\n\n{details}\n\n"
            f"- 上游相关文件 {plan['count']} 个，流程文件 {plan['playbooks']} 个，"
            f"冲突或需核查路径 {plan['conflicts']} 个。\n"
            f"- 技能目录 {len(plan['skills'])} 个。{names}\n"
            "- 保留唯一入口、8 个 Astra 角色和 Codex 适配目录。"
            "离线测试覆盖安装、角色、备份和回滚，不调用模型。\n"
            f"- [检查日志]({url})\n\n"
            "请人工检查指令、脚本和权限变化。仅在核查通过后手动合并到 codex-quality。"
            "合并不会更改本机安装。")
    return title, body


def publish(plan, branch, smoke=False):
    base, tree, check = plan["base"], plan["tree"], plan["check"]
    if remote(TARGET) != base:
        raise RuntimeError("Target moved while testing. Rerun on the new base.")
    pr = pull(branch)
    if not tree:
        if pr:
            draft_state(pr, True)
            summary("Pending diff reverted upstream. Prior proposal held as draft for review.")
        summary(f"No pstack changes. Base {base[:10]}, upstream pin {plan['start'][:10]}, adapter {check}. No PR created.")
        return None
    previous = remote(branch)
    if pr and pr["head"]["sha"] != previous:
        raise RuntimeError("PR changed during sync")
    if previous:
        git("fetch", "--quiet", "--no-tags", "origin", "refs/heads/" + branch)
        if (oid("FETCH_HEAD") != previous or git("show", "-s", "--format=%ae", previous) != EMAIL
                or not git("show", "-s", "--format=%s", previous).startswith("pstack-sync: ")):
            raise RuntimeError("Preserving manual changes on the proposed branch")
    same = bool(previous and git("rev-parse", previous+"^{tree}") == tree)
    title, body = describe(plan, smoke)
    draft = check != "passed"
    if pr and same and pr["title"] == title and pr["draft"] == draft:
        summary(f"Already current. Reused {pr['html_url']} without a new commit.")
        return pr
    if not pr and not smoke:
        closed = pull(branch, "closed")
        if closed and closed["title"] == title:
            summary("Previously closed by reviewer. Waiting for a new version.")
            return None
    if pr and draft:
        draft_state(pr, True)
    commit = previous
    if not same:
        parents = ["-p", base]
        if previous and previous != base:
            parents.extend(["-p", previous])
        env = dict(os.environ, GIT_AUTHOR_NAME=BOT, GIT_AUTHOR_EMAIL=EMAIL,
                   GIT_COMMITTER_NAME=BOT, GIT_COMMITTER_EMAIL=EMAIL)
        commit = git("commit-tree", tree, *parents, "-m", "pstack-sync: "+plan["tip"], env=env)
        git("-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
            "push", "origin", commit + ":refs/heads/" + branch)
    if pr:
        api("/pulls/"+str(pr["number"]), "PATCH", title=title, body=body)
        if not draft and pr["draft"]:
            # Only mark ready once GitHub shows the tested commit on this PR.
            confirm(pr["number"], branch, commit, True)
            draft_state(pr, False)
    else:
        pr = api("/pulls", "POST", title=title, body=body, base=TARGET, head=branch, draft=draft)
    result = confirm(pr["number"], branch, commit, draft)
    summary(f"{check} · {result['html_url']} · draft={draft}")
    return result


def main():
    if os.environ["GITHUB_REPOSITORY"] != REPO or os.environ["GITHUB_REF"] != "refs/heads/main":
        raise RuntimeError("Wrong repository or ref")
    smoke = os.environ.get("SMOKE") == "yes"
    if sys.argv[1] == "prepare":
        prepare(smoke)
        return
    plans = json.loads(PLAN.read_text("utf8"))
    if not smoke:
        plan, = plans
        publish(plan, "automation/pstack-" + plan["start"][:12])
        if plan["check"] != "passed":
            raise SystemExit("Review required. No merge attempted.")
        return
    branch = "automation/pstack-test-" + os.environ["GITHUB_RUN_ID"] + "-" + os.environ["GITHUB_RUN_ATTEMPT"]
    if remote(branch):
        raise RuntimeError("Test branch already exists")
    try:
        first = publish(plans[0], branch, True)
        again = publish(plans[0], branch, True)
        second = publish(plans[1], branch, True)
        recovered = publish(plans[0], branch, True)
        if (first["number"] != again["number"] or first["number"] != second["number"]
                or first["head"]["sha"] != again["head"]["sha"]
                or first["head"]["sha"] == second["head"]["sha"] or not second["draft"]
                or first["number"] != recovered["number"] or recovered["draft"]):
            raise RuntimeError("Smoke assertions failed")
    finally:
        pr = pull(branch)
        if pr:
            api("/pulls/" + str(pr["number"]), "PATCH", state="closed")
        if remote(branch):
            ref = api("/git/ref/heads/" + branch)["object"]["sha"]
            commit = api("/git/commits/" + ref)
            if (commit["author"]["email"] == EMAIL and commit["message"].startswith("pstack-sync: ")
                    and commit["tree"]["sha"] in {p["tree"] for p in plans}):
                api("/git/refs/heads/"+branch, "DELETE")
    if remote(branch) or pull(branch) or remote(TARGET) != plans[0]["base"]:
        raise RuntimeError("Smoke cleanup or target verification failed")
    summary("Smoke passed. Test PR closed, temporary branch removed, target unchanged.")


if __name__ == "__main__":
    main()
