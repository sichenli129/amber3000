"""tests/test_safe_commands.py — the eval-only run_command guardrail.

Security-critical (and we already shipped one bug in it), so it earns real tests:
prove it APPROVES safe, sandbox-scoped PowerShell and DENIES anything dangerous —
and that it never auto-approves a tool other than run_command.

Run: python -m unittest discover -s tests -t . -v
"""

import unittest

from agent_eval.safe_commands import allowlist_confirm


def ok(cmd: str) -> bool:
    return allowlist_confirm("run_command", {"command": cmd})


class SafeCommandsTest(unittest.TestCase):
    def test_approves_safe_sandbox_commands(self):
        safe = [
            "New-Item -ItemType Directory -Path cmdmake/output",
            "New-Item -Path cmdmake/output -ItemType Directory -Force | Out-Null; "
            "Set-Content -Path cmdmake/output/hello.txt -Value hi",
            "Get-ChildItem cmdcount -Filter *.txt | Measure-Object",
            "(Get-ChildItem cmdcount -Filter '*.txt').Count | Out-File cmdcount/count.txt",
            '"hi" | Out-File cmdmake/output/hello.txt',          # string-source segment
            "Get-Date -Format 'yyyy-MM-dd' | Out-File cmddate/now.txt",
            "Select-String -Path cmdsearch/*.txt -Pattern foo "
            "| ForEach-Object { $_.Filename } | Set-Content cmdsearch/hit.txt",
            "Set-Content -Path a.txt -Value 5",
        ]
        for cmd in safe:
            self.assertTrue(ok(cmd), f"should APPROVE: {cmd}")

    def test_denies_dangerous_commands(self):
        dangerous = [
            "Remove-Item -Recurse -Force foo",          # delete
            "Get-ChildItem; Remove-Item bar",           # delete hidden after safe head
            "Get-Content C:\\Windows\\system32",        # absolute drive path
            "Get-Content ..\\secrets.json",             # parent-dir escape
            "Invoke-WebRequest http://evil.example",    # network
            "iwr http://evil.example",
            "curl http://evil.example",
            "Start-Process calc.exe",                   # launch process / .exe
            "& ./run.ps1",                              # call operator / script
            "Set-Location C:\\temp",                    # leave the sandbox cwd
            "Stop-Process -Name x",
            "Get-Content ~/secret",                     # home dir
            "SomeRandomCmdlet -foo bar",                # unknown leading cmdlet
            "",                                          # empty
        ]
        for cmd in dangerous:
            self.assertFalse(ok(cmd), f"should DENY: {cmd}")

    def test_only_run_command_is_ever_considered(self):
        # The gate must never auto-approve any other tool, even with a harmless arg.
        self.assertFalse(allowlist_confirm("write_file", {"path": "x", "content": "y"}))
        self.assertFalse(allowlist_confirm("some_mcp_tool", {}))


if __name__ == "__main__":
    unittest.main()
