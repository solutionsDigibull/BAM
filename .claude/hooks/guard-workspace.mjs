#!/usr/bin/env node
// PreToolUse hook for Bash: keeps BAM work inside the one canonical workspace (docs/WORKSPACE-GOVERNANCE.md).
// Exit 2 = block, and stderr is shown to Claude. Advisory text lives in AGENTS.md; this enforces the parts a
// command line can show. It cannot see what a script does internally, so scripts/ops/workspace.sh audit is the backstop.
//
// Blocks:
//  1. `git clean` with -x/-X: it deletes the gitignored .workspace/ (protected state, recovery store, evidence).
//  2. `git worktree add` to a path outside <repo>/.claude/worktrees/ or <repo>/.workspace/tmp/.
//  3. `git clone`/`git init` of BAM into a new directory (a second checkout is how fragmentation started).
//  4. rm -r / mv of the .workspace/recovery or .workspace/state directories themselves.
import { execFileSync } from "node:child_process";
import path from "node:path";

let raw = "";
for await (const chunk of process.stdin) raw += chunk;
let input;
try { input = JSON.parse(raw); } catch { process.exit(0); }
const cmd = input?.tool_input?.command ?? "";
const cwd = input?.cwd || process.cwd();
if (!cmd) process.exit(0);

const block = (msg) => { process.stderr.write(`Blocked by .claude/hooks/guard-workspace.mjs: ${msg} See docs/WORKSPACE-GOVERNANCE.md.\n`); process.exit(2); };
const tokens = (s) => [...s.matchAll(/"((?:\\.|[^"\\])*)"|'([^']*)'|(\S+)/g)].map((m) => m[1] ?? m[2] ?? m[3]);
let root = "";
try { root = path.resolve(cwd, execFileSync("git", ["-C", cwd, "rev-parse", "--git-common-dir"], { encoding: "utf8" }).trim(), ".."); } catch { /* not in a repo: only the clone/init rule applies */ }
const under = (p, base) => { const r = path.relative(base, path.resolve(cwd, p)); return r && !r.startsWith("..") && !path.isAbsolute(r); };

for (const seg of cmd.split(/&&|\|\||;|\||\n/)) {
  const w = tokens(seg.trim());
  while (w.length && /^[A-Za-z_][A-Za-z0-9_]*=/.test(w[0])) w.shift();
  const exe = (w[0] || "").split(/[\\/]/).pop();
  const sub = w[1] === "-C" ? w[3] : w[1];
  const rest = w.slice(w.indexOf(sub) + 1);
  if (exe === "git" && sub === "clean" && rest.some((t) => /^-[a-zA-Z]*[xX]/.test(t)))
    block("`git clean -x/-X` would delete the gitignored .workspace/ (secrets state, recovery store, evidence). Use `git clean -fd` without -x.");
  if (exe === "git" && sub === "worktree" && rest[0] === "add" && root) {
    const args = rest.slice(1); const pos = []; // first non-option arg that is not a value of -b/-B
    for (let i = 0; i < args.length; i++) { if (args[i] === "-b" || args[i] === "-B" || args[i] === "--reason") { i++; continue; } if (!args[i].startsWith("-")) pos.push(args[i]); }
    const target = pos[0];
    if (target && !under(target, path.join(root, ".claude/worktrees")) && !under(target, path.join(root, ".workspace/tmp")))
      block(`worktree '${target}' is outside the sanctioned roots (.claude/worktrees/ or .workspace/tmp/). One task = one branch = one worktree under those roots, removed when the task ends.`);
  }
  if (exe === "git" && (sub === "clone" || sub === "init") && /bam|sbam/i.test(seg))
    block("do not create a second BAM checkout. Use a worktree under .claude/worktrees/ or .workspace/tmp/.");
  if ((exe === "rm" || exe === "mv") && /\.workspace\/(recovery|state)\/?(\s|$|["'])/.test(seg + " "))
    block("the .workspace/recovery and .workspace/state directories are the controlled recovery/secret stores; do not remove or move them wholesale.");
}
process.exit(0);
