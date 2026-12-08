"""agent_eval/safe_commands.py — the eval-only allowlist guardrail for run_command.

⚠ THIS DOES NOT TOUCH THE LIVE GATE. In the real app, run_command still pauses
and asks the owner (允许/拒绝). This module exists ONLY so the headless harness
can let *provably safe, sandbox-scoped* PowerShell run unattended — so we can
measure whether Ivy wields PowerShell correctly — while anything risky still
fails closed.

Defense in depth, deny-by-default:
  1. Only run_command is ever considered (any other non-safe tool → deny).
  2. A hard DENYLIST of dangerous tokens vetoes the command outright, even if it
     would otherwise pass the allowlist (belt and suspenders).
  3. An ALLOWLIST of safe leading cmdlets must match EVERY pipe/;/newline segment,
     or the command is denied.

run_command already runs with cwd = agent_workspace, and the denylist blocks
absolute paths / parent traversal / cd / script & binary execution, so an
approved command stays inside the sandbox.
"""

import re

# Cmdlets (and common aliases) a command segment may START with. Read/query +
# create/write/move WITHIN the sandbox. Intentionally conservative — widen only
# when a task genuinely needs it.
_SAFE_LEADING = {
    "new-item", "mkdir", "md",
    "get-childitem", "ls", "dir", "gci",
    "get-content", "cat", "type", "gc",
    "get-item", "test-path", "split-path", "join-path", "resolve-path",
    "measure-object", "measure",
    "select-string", "sls",
    "select-object", "select",
    "sort-object", "sort",
    "where-object", "where", "?",
    "foreach-object", "foreach", "%",
    "group-object", "group",
    "get-date",
    "set-content", "sc", "add-content", "ac", "out-file",
    "write-output", "echo", "write-host",
    "out-null", "out-string",
    "move-item", "mv", "move", "mi",
    "copy-item", "cp", "copy", "ci",
    "rename-item", "ren", "rni",
}

# If ANY of these appear anywhere (case-insensitive), the command is denied —
# even if it would otherwise pass the allowlist.
_DENY = (
    "remove-item", "rmdir", "erase",
    "format-", "clear-content", "clear-item",
    "stop-", "restart-", "shutdown", "start-process",
    "invoke-", "iex", "iwr", "curl", "wget",
    "set-executionpolicy", "new-service", "regedit",
    "cmd.exe", "powershell", "pwsh",
    "set-location", "push-location", "pop-location",
    "get-credential", "export-", "add-type", "import-module",
    ".ps1", ".bat", ".cmd", ".exe", ".dll",
    "..", ":\\", ":/", "\\\\", "~", "$env", "&",
)

_LEADING_RE = re.compile(r"^[\s(@$]*([\w-]+)")


def allowlist_confirm(tool_name: str, args: dict) -> bool:
    """Eval-only confirm callback. Approve ONLY provably-safe run_command calls.

    Note: a *wrong-but-harmless* command (e.g. `mkdir -p foo`, a Unix-ism) IS
    approved — it then fails at PowerShell runtime, which is exactly the recovery
    behavior we want to measure. We block what is *dangerous*, not what is wrong.
    """
    if tool_name != "run_command":
        return False  # nothing else is auto-approved, ever
    cmd = (args or {}).get("command", "") or ""
    low = cmd.lower()
    if any(tok in low for tok in _DENY):
        return False
    segments = [s.strip() for s in re.split(r"[|;\n]", cmd) if s.strip()]
    if not segments:
        return False
    for seg in segments:
        # A segment starting with a string/number/variable/subexpression is a data
        # source, not a cmdlet invocation — safe on its own (the denylist above
        # already vetoed any dangerous cmdlet anywhere in the whole command).
        if seg[0] in ("\"", "'", "$", "(", "@") or seg[0].isdigit():
            continue
        m = _LEADING_RE.match(seg)
        if not m or m.group(1).lower() not in _SAFE_LEADING:
            return False
    return True
