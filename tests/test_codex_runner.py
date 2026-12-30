"""Runner tests with fake Codex processes and disposable Git checkouts."""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
from typing import Any
import unittest
from unittest.mock import patch

SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent / "plugin" / "skills" / "antigravity-codex-delegate" / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import codex_runner as runner


class RunnerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.out = self.root / "output.md"
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        env = patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        home = patch.object(Path, "home", return_value=self.home)
        home.start()
        self.addCleanup(home.stop)

    def invoke(self, *args: Any) -> tuple[int, str, str]:
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = runner.main(list(map(str, args)))
            except SystemExit as error:
                code = int(error.code) if error.code is not None else 0
        return code, stdout.getvalue(), stderr.getvalue()

    def sidecar(self, suffix: str) -> Path:
        return self.out.with_name(self.out.name + suffix)

    def config(self, content: str) -> Path:
        config = self.home / ".codex" / "config.toml"
        config.parent.mkdir(exist_ok=True)
        config.write_text(content, encoding="utf-8")
        return config


class CommandTests(RunnerTestCase):
    def setUp(self) -> None:
        super().setUp()
        subprocess_patch = patch.object(
            runner.subprocess, "run", side_effect=self.fake_subprocess
        )
        subprocess_patch.start()
        self.addCleanup(subprocess_patch.stop)
        self.codex = self.root / "codex"
        resolver = patch.object(runner, "resolve_codex_bin", return_value=str(self.codex))
        resolver.start()
        self.addCleanup(resolver.stop)
        self.commands = []
        self.git_repo = False
        self.login_code = 0
        self.help_text = "--approve-for-me --ignore-user-config --worktree --output-schema --json"
        self.diff = ""
        self.result_text = "Finished task"
        self.valid_refs = {"HEAD", "main^{commit}"}
        self.on_launch = None

    def fake_subprocess(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if argv[0] == "git" and argv[1] == "-C":
            sub = tuple(argv[3:])
            if sub == ("rev-parse", "--is-inside-work-tree"):
                rc, out = (0, "true\n") if self.git_repo else (128, "")
            elif sub[:3] == ("rev-parse", "--verify", "--quiet"):
                rc, out = (0, "deadbeef\n") if self.git_repo and sub[3] in self.valid_refs else (1, "")
            elif sub == ("status", "--short"):
                rc, out = (0, " M sample.txt\n")
            elif sub[:4] == ("diff", "--no-ext-diff", "--no-textconv", "--stat"):
                rc, out = (0, " sample.txt | 4 +++-\n")
            elif sub[:3] == ("diff", "--no-ext-diff", "--no-textconv"):
                rc, out = (0, self.diff)
            else:
                raise AssertionError(f"unexpected fake git args: {sub}")
            return subprocess.CompletedProcess(argv, rc, out, "")
        if argv[1:] == ["exec", "--help"]:
            return subprocess.CompletedProcess(argv, 0, self.help_text, "")
        if argv[1:] == ["--version"]:
            return subprocess.CompletedProcess(argv, 0, f"{Path(argv[0]).name} 1.0\n", "")
        if argv[1:] == ["login", "status"]:
            return subprocess.CompletedProcess(argv, self.login_code, "", "Login status\n")
        self.assertEqual(argv[:2], [str(self.codex), "exec"])
        self.commands.append((argv, kwargs))
        if self.on_launch:
            self.on_launch()
        kwargs["stdout"].write(b'{"type":"thread.started","thread_id":"new-session"}\n')
        kwargs["stdout"].write(b'{"type":"turn.completed","usage":{"input_tokens":4,"output_tokens":2}}\n')
        kwargs["stderr"].write(b"private diagnostic\n")
        outfile = Path(argv[argv.index("-o") + 1])
        if self.result_text is not None:
            outfile.write_text(self.result_text, encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0)

    def run_mode(self, mode: str, *args: Any) -> tuple[int, str, str]:
        return self.invoke(mode, "--workspace", self.workspace, "--out", self.out, *args)

    def overrides(self, argv: list[str]) -> list[str]:
        return [argv[index + 1] for index, value in enumerate(argv) if value == "-c"]

    def test_execute_argv_artifacts_and_default_isolation(self) -> None:
        config = self.config(
            'model = "selected"\nservice_tier = "fast"\n'
            'model_reasoning_effort = "xhigh"\napproval_policy = "never"\n'
            '[features]\nrespect_system_proxy = true\nother = true\n'
        )
        original = config.read_bytes()
        code, stdout, stderr = self.run_mode("execute", "--prompt", "task", "--json-result")
        self.assertEqual((code, stderr), (0, ""))
        argv, kwargs = self.commands[-1]
        self.assertEqual(argv[2:6], ["--approve-for-me", "--color", "never", "--json"])
        self.assertIn("--ignore-user-config", argv)
        self.assertIn("--skip-git-repo-check", argv)
        self.assertFalse(any(arg.startswith("--dangerously-") for arg in argv))
        self.assertEqual(argv[-1], runner.PROMPT_HEADER)
        self.assertEqual(kwargs["input"], b"task")
        self.assertEqual(Path(kwargs["cwd"]), self.workspace)
        self.assertEqual(kwargs["timeout"], 600)
        self.assertCountEqual(self.overrides(argv), [
            'model="selected"', 'service_tier="fast"', 'features.respect_system_proxy=true',
            'model_reasoning_effort="high"',
            'features.multi_agent=false', 'features.multi_agent_v2=false',
        ])
        result = json.loads(stdout)
        self.assertEqual(result["mode"], "execute")
        self.assertEqual(result["preset"], "standard")
        self.assertEqual(result["model"], "selected")
        self.assertEqual(result["effort"], "high")
        self.assertFalse(result["codex_subagents_allowed"])
        self.assertTrue(result["ok"])
        self.assertEqual(result["exit_code"], 0)
        self.assertGreaterEqual(result["elapsed_sec"], 0)
        self.assertEqual(result["out_file"], str(self.out))
        self.assertEqual(result["effective_workspace"], str(self.workspace.resolve()))
        self.assertEqual(result["events_file"], str(self.sidecar(".events.jsonl")))
        self.assertEqual(result["log_file"], str(self.sidecar(".log")))
        self.assertEqual(result["session_id"], "new-session")
        self.assertEqual(result["usage"]["total_tokens"], 6)
        self.assertEqual(result["result"], "Finished task")
        self.assertEqual(self.sidecar(".session_id").read_text().strip(), "new-session")
        meta = json.loads(self.sidecar(".session.json").read_text())
        self.assertEqual(meta["workspace"], str(self.workspace.resolve()))
        self.assertIn("thread.started", self.sidecar(".events.jsonl").read_text())
        self.assertEqual(self.sidecar(".log").read_text(), "private diagnostic\n")
        if os.name != "nt":
            for path in (self.out, self.sidecar(".events.jsonl"), self.sidecar(".log"), self.sidecar(".session_id")):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(config.read_bytes(), original)

    def test_explicit_config_and_no_isolate_effort(self) -> None:
        self.config(
            'model = "user-model"\nservice_tier = "fast"\nmodel_reasoning_effort = "xhigh"\n'
            '[features]\nrespect_system_proxy = true\n'
        )
        for flags, effort, isolate in (
            (["--effort", "medium"], "medium", True),
            (["--use-config-effort"], "xhigh", True),
            (["--no-isolate"], "high", False),
            (["--no-isolate", "--use-config-effort"], "xhigh", False),
            (["--no-isolate", "--use-config-effort", "--effort", "low"], "low", False),
        ):
            with self.subTest(flags=flags):
                self.assertEqual(self.run_mode("execute", "--prompt", "task", "--overwrite", *flags)[0], 0)
                argv, _ = self.commands[-1]
                self.assertEqual("--ignore-user-config" in argv, isolate)
                self.assertIn(f'model_reasoning_effort="{effort}"', self.overrides(argv))
                if not isolate:
                    self.assertEqual(self.overrides(argv), [
                        f'model_reasoning_effort="{effort}"',
                        'features.multi_agent=false', 'features.multi_agent_v2=false',
                    ])
        code, _, _ = self.run_mode(
            "execute", "--prompt", "task", "--overwrite", "--no-isolate", "--model", "explicit",
            "--tier", 'value "with" quotes',
        )
        self.assertEqual(code, 0)
        argv, _ = self.commands[-1]
        self.assertEqual(argv[argv.index("-m") + 1], "explicit")
        self.assertIn('service_tier=' + json.dumps('value "with" quotes'), self.overrides(argv))

    def test_preset_override_precedence_and_subagent_flags(self) -> None:
        self.config('model = "cfg-model"\nmodel_reasoning_effort = "xhigh"\n')
        code, stdout, _ = self.run_mode("execute", "--prompt", "task", "--preset", "fast", "--json-result")
        self.assertEqual(code, 0)
        res = json.loads(stdout)
        self.assertEqual((res["preset"], res["effort"], res["codex_subagents_allowed"]), ("fast", "medium", False))
        argv, _ = self.commands[-1]
        self.assertIn("features.multi_agent=false", self.overrides(argv))
        self.assertIn("features.multi_agent_v2=false", self.overrides(argv))

        # Explicit --effort overrides --preset fast default
        code, stdout, _ = self.run_mode(
            "execute", "--prompt", "task", "--overwrite", "--preset", "fast", "--effort", "high", "--json-result"
        )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout)["effort"], "high")

        # --preset deep --effort xhigh + --allow-codex-subagents enables multi_agent_v2
        code, stdout, _ = self.run_mode(
            "execute", "--prompt", "task", "--overwrite", "--preset", "deep", "--effort", "xhigh",
            "--allow-codex-subagents", "--json-result",
        )
        self.assertEqual(code, 0)
        res = json.loads(stdout)
        self.assertEqual((res["preset"], res["effort"], res["codex_subagents_allowed"]), ("deep", "xhigh", True))
        argv, _ = self.commands[-1]
        self.assertIn("features.multi_agent_v2=true", self.overrides(argv))
        self.assertNotIn("features.multi_agent=false", self.overrides(argv))

        # Default disabled subagent flags apply consistently to review, resume, and fork
        self.run_mode("review", "--overwrite", "--adversarial")
        self.assertIn("features.multi_agent=false", self.overrides(self.commands[-1][0]))
        self.run_mode("resume", "--prompt", "more", "--session", "sid-1")
        self.assertIn("features.multi_agent=false", self.overrides(self.commands[-1][0]))
        self.run_mode("fork", "--prompt", "branch", "--session", "sid-1")
        self.assertIn("features.multi_agent=false", self.overrides(self.commands[-1][0]))

    def test_review_adversarial_structured_and_scope_validation(self) -> None:
        schema = self.root / "review.json"
        schema.write_text(json.dumps({
            "type": "object",
            "additionalProperties": False,
            "required": ["verdict", "findings"],
            "properties": {
                "verdict": {"type": "string", "enum": ["approve", "request_changes"]},
                "findings": {"type": "array", "items": {"type": "string"}},
            },
        }))
        prompt_file = self.root / "review.txt"
        prompt_file.write_text("Focus on error handling.")
        self.git_repo = True
        self.result_text = '{"verdict":"approve","findings":[]}'
        code, stdout, _ = self.run_mode(
            "review", "--adversarial", "--base", "main",
            "--prompt-file", prompt_file, "--structured", "--schema", schema, "--json-result",
        )
        self.assertEqual(code, 0)
        argv, kwargs = self.commands[-1]
        self.assertEqual(argv[2:7], ["-s", "read-only", "--color", "never", "--json"])
        self.assertNotIn("--approve-for-me", argv)
        self.assertNotIn("--skip-git-repo-check", argv)
        self.assertEqual(argv[argv.index("--output-schema") + 1], str(schema))
        self.assertIn("adversarial", argv[-1].lower())
        for text in (b"main", b"Focus on error handling."):
            self.assertIn(text, kwargs["input"])
        summary = json.loads(stdout)
        self.assertEqual(summary["result"], {"verdict": "approve", "findings": []})
        self.assertNotIn("git_diff_preview", summary)

        # Mutually exclusive --base and --uncommitted
        self.assertEqual(self.run_mode("review", "--base", "main", "--uncommitted")[0], 2)
        # Invalid git ref
        self.assertEqual(self.run_mode("review", "--base", "no-such-branch")[0], 2)
        # --out inside audited workspace rejected (including symlink pointing outside workspace)
        inside_out = self.workspace / "review.md"
        self.assertEqual(self.invoke("review", "--workspace", self.workspace, "--out", inside_out, "--adversarial")[0], 2)
        outside_target = self.root / "outside.md"
        inside_symlink = self.workspace / "symlink.md"
        with self.subTest(output="symlink"):
            try:
                inside_symlink.symlink_to(outside_target)
            except OSError:
                if os.name == "nt":
                    self.skipTest("Windows symlink creation is unavailable")
                raise
            self.assertEqual(
                self.invoke("review", "--workspace", self.workspace, "--out", inside_symlink, "--adversarial")[0], 2
            )
        # Non-git repo rejects --uncommitted
        self.git_repo = False
        self.assertEqual(self.run_mode("review", "--uncommitted")[0], 2)

    def test_structured_validation_fails_on_bad_or_missing_output(self) -> None:
        schema = self.root / "review.json"
        schema.write_text(json.dumps({
            "type": "object",
            "additionalProperties": False,
            "required": ["verdict"],
            "properties": {"verdict": {"type": "string", "enum": ["approve"]}},
        }))
        self.result_text = "not json"
        code, stdout, _ = self.run_mode("review", "--adversarial", "--schema", schema, "--json-result")
        self.assertEqual(code, 3)
        payload = json.loads(stdout)
        self.assertFalse(payload["ok"])
        self.assertIn("schema validation failed", payload["schema_error"])

        self.result_text = '{"verdict":"wrong"}'
        code, stdout, _ = self.run_mode(
            "review", "--adversarial", "--overwrite", "--schema", schema, "--json-result"
        )
        self.assertEqual(code, 3)
        self.assertFalse(json.loads(stdout)["ok"])

        self.result_text = None
        code, stdout, _ = self.run_mode(
            "review", "--adversarial", "--overwrite", "--schema", schema, "--json-result"
        )
        self.assertEqual(code, 3)
        self.assertIn("empty or missing", json.loads(stdout)["schema_error"])

    def test_review_requires_scope_and_schema_path(self) -> None:
        self.assertEqual(self.run_mode("review")[0], 2)
        self.assertEqual(self.run_mode("review", "--adversarial", "--schema", self.root / "missing")[0], 2)
        self.assertFalse(self.commands)

    def test_default_structured_schema_resolution(self) -> None:
        fake_module = self.root / "bin" / "codex_runner.py"
        resources = self.root / "resources"
        resources.mkdir()
        (resources / "report.schema.json").write_text("{}")
        self.result_text = "{}"
        with patch.object(runner, "__file__", str(fake_module)):
            self.assertEqual(self.run_mode("execute", "--prompt", "task", "--structured")[0], 0)
            argv, _ = self.commands[-1]
            self.assertEqual(argv[argv.index("--output-schema") + 1], str(resources / "report.schema.json"))
            self.assertEqual(self.run_mode("review", "--adversarial", "--overwrite", "--structured")[0], 2)

    def test_resume_flag_order_and_workspace_binding(self) -> None:
        schema = self.root / "report.json"
        schema.write_text("{}")
        self.result_text = "{}"
        code, _, _ = self.run_mode(
            "resume", "--prompt", "continue", "--session", "known-session",
            "--model", "chosen", "--schema", schema,
        )
        self.assertEqual(code, 0)
        argv, kwargs = self.commands[-1]
        self.assertEqual(argv[2:8], ["--approve-for-me", "--color", "never", "-C", str(self.workspace.resolve()), "resume"])
        self.assertEqual(argv[-2:], ["known-session", "-"])
        for flag in ("--json", "--ignore-user-config", "--output-schema", "-o", "-m", "-c", "--skip-git-repo-check"):
            self.assertGreater(argv.index(flag), argv.index("resume"))
        self.assertEqual(kwargs["input"], b"continue")

        # Mismatched workspace against recorded .session.json must fail closed
        other_ws = self.root / "other_ws"
        other_ws.mkdir()
        code, _, stderr = self.invoke("resume", "--workspace", other_ws, "--out", self.out, "--prompt", "continue")
        self.assertEqual(code, 2)
        self.assertIn("workspace mismatch", stderr)

        # Explicit --session ignores unrelated .session.json sidecar with a different session_id
        self.sidecar(".session.json").write_text(json.dumps({
            "session_id": "different-session",
            "workspace": str(other_ws),
        }))
        code, _, _ = self.invoke(
            "resume", "--workspace", self.workspace, "--out", self.out,
            "--session", "explicit-target", "--prompt", "continue",
        )
        self.assertEqual(code, 0)
        self.assertEqual(Path(self.commands[-1][1]["cwd"]), self.workspace.resolve())

        # Corrupt .session.json fails closed for implicit resume
        self.sidecar(".session_id").write_text("known-session\n")
        self.sidecar(".session.json").write_text("{corrupt")
        code, _, stderr = self.run_mode("resume", "--prompt", "continue")
        self.assertEqual(code, 2)
        self.assertIn("corrupt session metadata", stderr)

    def test_resume_missing_and_conflicting_target_preserve_artifacts(self) -> None:
        self.out.write_text("prior result")
        self.sidecar(".events.jsonl").write_text("prior events")
        for flags in ([], ["--session", "present", "--allow-last"], ["--session", "--", "--allow-last"]):
            with self.subTest(flags=flags):
                self.assertEqual(self.run_mode("resume", "--prompt", "continue", *flags)[0], 2)
        self.assertEqual(self.out.read_text(), "prior result")
        self.assertEqual(self.sidecar(".events.jsonl").read_text(), "prior events")
        self.assertFalse(self.commands)

    def test_resume_last_and_read_only(self) -> None:
        self.assertEqual(self.run_mode("resume", "--prompt", "continue", "--allow-last", "--read-only")[0], 0)
        argv, _ = self.commands[-1]
        self.assertEqual(argv[2:9], ["-s", "read-only", "--color", "never", "-C", str(self.workspace.resolve()), "resume"])
        self.assertEqual(argv[-2:], ["--last", "-"])
        self.assertNotIn("--approve-for-me", argv)

    def test_fork_preserves_prior_out_on_launch_and_updates_session(self) -> None:
        for file in (self.out, self.sidecar(".events.jsonl"), self.sidecar(".session_id")):
            file.write_text("source-session\n")

        def on_launch() -> None:
            # Staged execution must NOT wipe prior destination before Codex returns
            self.assertEqual(self.out.read_text(), "source-session\n")
            self.assertEqual(self.sidecar(".session_id").read_text(), "source-session\n")

        self.on_launch = on_launch
        code, _, _ = self.run_mode("fork", "--prompt", "fork it")
        self.assertEqual(code, 0)
        argv, kwargs = self.commands[-1]
        self.assertEqual(argv[2:8], ["--approve-for-me", "--color", "never", "-C", str(self.workspace.resolve()), "fork"])
        self.assertEqual(argv[-2:], ["source-session", "-"])
        for flag in ("--json", "--ignore-user-config", "-o", "-c", "--skip-git-repo-check"):
            self.assertGreater(argv.index(flag), argv.index("fork"))
        self.assertEqual(kwargs["input"], b"fork it")
        self.assertEqual(self.sidecar(".session_id").read_text().strip(), "new-session")

    def test_explicit_missing_session_file_does_not_use_previous_output(self) -> None:
        self.sidecar(".session_id").write_text("unintended-session")
        for mode in ("resume", "fork"):
            self.assertEqual(self.run_mode(mode, "--prompt", "task", "--session-file", self.root / "missing")[0], 2)
        self.assertFalse(self.commands)

    def test_fork_can_select_an_explicit_session_file_in_read_only_mode(self) -> None:
        source = self.root / "source.session"
        source.write_text("explicit-source\n")
        self.sidecar(".session_id").write_text("previous-fork")
        code, _, _ = self.run_mode(
            "fork", "--prompt", "fork it", "--read-only", "--session-file", source,
        )
        self.assertEqual(code, 0)
        argv, _ = self.commands[-1]
        self.assertEqual(argv[2:9], ["-s", "read-only", "--color", "never", "-C", str(self.workspace.resolve()), "fork"])
        self.assertEqual(argv[-2:], ["explicit-source", "-"])
        self.assertEqual(source.read_text(), "explicit-source\n")

    def test_execute_and_review_refuse_overwrite_without_flag(self) -> None:
        self.out.write_text("do not lose me")
        self.assertEqual(self.run_mode("execute", "--prompt", "task")[0], 2)
        self.assertEqual(self.run_mode("review", "--adversarial")[0], 2)
        self.assertEqual(self.out.read_text(), "do not lose me")
        self.assertFalse(self.commands)

    def test_output_does_not_overwrite_schema_config_or_stale_artifacts_on_validation_failure(self) -> None:
        self.out.write_text("prior result")
        config = self.config('model = "kept"')
        for args in (("--out", self.out, "--schema", self.out, "--overwrite"), ("--out", config, "--overwrite")):
            self.assertEqual(self.invoke("execute", "--prompt", "task", *args)[0], 2)
        directory = self.sidecar(".events.jsonl")
        directory.mkdir()
        self.assertEqual(self.run_mode("execute", "--prompt", "task", "--overwrite")[0], 2)
        self.assertEqual(self.out.read_text(), "prior result")
        self.assertEqual(config.read_text(), 'model = "kept"')
        self.assertFalse(self.commands)

    def test_attempt_to_reuse_active_output_is_rejected(self) -> None:
        def overlapping_run() -> None:
            code, _, stderr = self.run_mode("execute", "--prompt", "overlapping", "--overwrite")
            self.assertEqual(code, 2)
            self.assertIn("output is locked", stderr)

        self.on_launch = overlapping_run
        self.assertEqual(self.run_mode("execute", "--prompt", "first")[0], 0)
        self.assertEqual(len(self.commands), 1)
        self.assertFalse(self.sidecar(".lock").exists())
        self.assertEqual(self.out.read_text(), "Finished task")

    def test_default_output_is_unique_and_has_expected_location(self) -> None:
        with patch.object(runner.tempfile, "gettempdir", return_value=str(self.root)), \
             patch.object(runner.time, "time", return_value=1200):
            results = [self.invoke("execute", "--prompt", "task", "--json-result") for _ in range(2)]
        paths = []
        for code, stdout, _ in results:
            self.assertEqual(code, 0)
            paths.append(Path(json.loads(stdout)["out_file"]))
        self.assertEqual(paths[0], self.root / "antigravity-codex-delegate" / f"run-1200-{os.getpid()}.md")
        self.assertNotEqual(paths[0], paths[1])
        self.assertEqual(paths[0].parent, paths[1].parent)

    def test_execute_git_diff_preview_is_truncated(self) -> None:
        self.git_repo = True
        self.diff = "".join(f"line {index}\n" for index in range(1, 126))
        code, stdout, _ = self.run_mode("execute", "--prompt", "task", "--json-result")
        self.assertEqual(code, 0)
        result = json.loads(stdout)
        self.assertIn("sample.txt", result["git_status"])
        self.assertIn("sample.txt", result["git_diff_stat"])
        preview = result["git_diff_preview"].splitlines()
        self.assertEqual(preview[:120], self.diff.splitlines()[:120])
        self.assertEqual(len(preview), 121)
        self.assertIn("truncated", preview[-1].lower())

    def test_timeout_preserves_partial_events_and_hides_log(self) -> None:
        def timeout() -> None:
            argv, kwargs = self.commands[-1]
            kwargs["stdout"].write(b'{"session_id":"partial"}\n')
            kwargs["stderr"].write(b"private diagnostic\n")
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

        self.on_launch = timeout
        code, stdout, stderr = self.run_mode("execute", "--prompt", "task", "--timeout", "1", "--json-result")
        self.assertEqual(code, 124)
        self.assertEqual(json.loads(stdout)["session_id"], "partial")
        self.assertNotIn("private diagnostic", stdout + stderr)
        self.assertIn("private diagnostic", self.sidecar(".log").read_text())

    def test_doctor_reports_tools_flags_and_login_exit(self) -> None:
        self.config('model = "doctor-model"\nprivate = "do not expose"\n')
        code, stdout, _ = self.invoke("doctor", "--json")
        self.assertEqual(code, 0)
        report = json.loads(stdout)
        self.assertEqual(report["codex_bin"], str(self.codex))
        self.assertTrue(report["exec_flags"]["--worktree"])
        self.assertEqual(report["config"], {"model": "doctor-model"})
        self.login_code = 1
        self.assertEqual(self.invoke("doctor", "--json")[0], 1)
        with patch.object(runner, "resolve_codex_bin", return_value=None):
            self.assertEqual(self.invoke("doctor", "--json")[0], 1)

    def test_doctor_uses_running_python_executable(self) -> None:
        executable = str(self.root / "Python Runtime" / "python.exe")
        with patch.object(runner.sys, "executable", executable), \
             patch.object(runner, "probe", wraps=runner.probe) as probe:
            code, stdout, _ = self.invoke("doctor", "--json")
        self.assertEqual(code, 0)
        probe.assert_any_call([executable, "--version"], runner.build_subprocess_env())
        self.assertEqual(json.loads(stdout)["python_version"], "python.exe 1.0")

    def test_verbose_writes_diagnostics_to_stderr_with_valid_json_stdout(self) -> None:
        code, stdout, stderr = self.run_mode("execute", "--prompt", "task", "--json-result", "--verbose")
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(stdout)["ok"])
        self.assertEqual(stderr, "private diagnostic\n")

    def test_protected_state_path_cannot_be_passed_as_artifact(self) -> None:
        self.config("")
        state = self.home / ".codex" / "state_5.sqlite"
        self.assertEqual(self.invoke("execute", "--out", state, "--prompt", "task")[0], 2)
        with self.subTest(output="symlink"):
            alias = self.root / "alias"
            try:
                alias.symlink_to(state)
            except OSError:
                if os.name == "nt":
                    self.skipTest("Windows symlink creation is unavailable")
                raise
            self.assertEqual(self.invoke("execute", "--out", alias, "--prompt", "task")[0], 2)
        self.assertFalse(self.commands)
        self.assertFalse(state.exists())


class LocalDataTests(RunnerTestCase):
    def test_codex_discovery_and_fallback_path(self) -> None:
        local_bin = self.home / ".local" / "bin"
        custom = str(self.root / "custom")
        env = {"PATH": ""}
        if os.name == "nt":
            appdata = self.root / "roaming"
            local_appdata = self.root / "local"
            env.update(APPDATA=str(appdata), LOCALAPPDATA=str(local_appdata), PATHEXT=".COM;.EXE;.BAT;.CMD")
            binary = appdata / "npm" / "codex.cmd"
            fallback = [str(binary.parent), str(local_appdata / "Programs"), str(local_bin)]
        else:
            binary = local_bin / "codex"
            fallback = [str(local_bin), "/opt/homebrew/bin", "/usr/local/bin", str(self.home / ".npm-global/bin")]
        binary.parent.mkdir(parents=True)
        binary.touch()
        if os.name != "nt":
            binary.chmod(0o755)
        with patch.dict(os.environ, env):
            self.assertEqual(Path(runner.resolve_codex_bin()), binary)
            os.environ["PATH"] = os.pathsep.join((custom, str(binary.parent), custom))
            path = runner.build_subprocess_env()["PATH"].split(os.pathsep)
        self.assertEqual(path, [custom, *fallback])

    def test_windows_fallback_path_defaults_to_home(self) -> None:
        with patch.dict(os.environ, {"PATH": ""}), \
             patch.object(runner, "Path", type(self.home)), \
             patch.object(runner.os, "name", "nt"):
            os.environ.pop("APPDATA", None)
            os.environ.pop("LOCALAPPDATA", None)
            path = runner.build_subprocess_env()["PATH"].split(os.pathsep)
        self.assertEqual(path, [
            str(self.home / "AppData/Roaming/npm"),
            str(self.home / "AppData/Local/Programs"),
            str(self.home / ".local/bin"),
        ])

    def test_chmod_private_is_no_op_on_windows(self) -> None:
        with patch.object(runner.os, "name", "nt"), patch.object(runner.os, "chmod") as chmod:
            runner.chmod_private(3)
            runner.chmod_private(self.home, 0o700)
        chmod.assert_not_called()

    def test_create_managed_worktree_uses_platform_null_device_for_hooks(self) -> None:
        env = {}
        git_results = [
            subprocess.CompletedProcess([], 0, "deadbeef\n", ""),
            subprocess.CompletedProcess([], 0, f"{self.workspace / '.git'}\n", ""),
            subprocess.CompletedProcess([], 0, "filter.custom.smudge evil-cmd\nfilter.custom.required true\n", ""),
            subprocess.CompletedProcess([], 0, "", ""),
        ]
        with patch.object(runner, "git", side_effect=git_results) as git, \
             patch.object(runner.tempfile, "gettempdir", return_value=str(self.root)), \
             patch.object(runner.os, "devnull", "NUL"):
            runner.create_managed_worktree(self.workspace, env)
            self.assertIn(f"core.hooksPath={os.devnull}", git.call_args.args)
            self.assertIn("filter.custom.smudge=", git.call_args.args)
            self.assertIn("filter.custom.required=false", git.call_args.args)

    def test_jsonl_parser_uses_completed_turn_totals(self) -> None:
        events = self.sidecar(".events.jsonl")
        events.write_text(
            'noise\nnull\n{"type":"thread.started","thread_id":"found"}\n'
            '{"type":"turn.completed","usage":{"input_tokens":10,"cached_input_tokens":4,"output_tokens":5,'
            '"reasoning_output_tokens":2,"total_tokens":15}}\n'
            '{"type":"turn.completed","usage":{"input_tokens":8,"output_tokens":3,"reasoning_output_tokens":1}}\n'
            '{"type":"other","usage":{"input_tokens":500}}\n'
        )
        self.assertEqual(runner.parse_events(events), ("found", {
            "input_tokens": 18, "cached_input_tokens": 4, "output_tokens": 8,
            "reasoning_output_tokens": 3, "total_tokens": 26,
        }))

    def test_legacy_python_reads_whitelisted_toml_settings(self) -> None:
        self.config(
            'model = "with \\"quotes\\"" # comment\nservice_tier = \'fast # tier\'\n'
            'model_reasoning_effort = "high"\n[features]\nrespect_system_proxy = true\n'
            '[profiles.test]\nmodel = "ignored"\n'
        )
        with patch.object(runner, "tomllib", None):
            self.assertEqual(runner.read_config(), {
                "model": 'with "quotes"', "service_tier": "fast # tier",
                "model_reasoning_effort": "high", "features": {"respect_system_proxy": True},
            })

    def test_legacy_python_keeps_whitelist_with_unrelated_containers(self) -> None:
        self.config(
            '"model" = "kept"\nfeatures = { other = [1, 2], respect_system_proxy = true }\n'
            '[mcp_servers.example]\nargs = [\n  "one", # comment\n  "two",\n]\n'
            "note = '''\nmodel = 'ignored'\n'''\n"
        )
        with patch.object(runner, "tomllib", None):
            self.assertEqual(runner.read_config(), {
                "model": "kept", "features": {"respect_system_proxy": True},
            })

    def test_malformed_config_does_not_supply_whitelist_settings(self) -> None:
        self.config('model = "first"\nmodel = "duplicate"\n')
        self.assertEqual(runner.read_config(), {})
        with patch.object(runner, "tomllib", None):
            self.assertEqual(runner.read_config(), {})

    def test_model_cache_and_missing_cache(self) -> None:
        code, output, _ = self.invoke("list-models", "--json")
        payload = json.loads(output)
        self.assertEqual(code, 0)
        self.assertEqual(payload["models"], [])
        self.assertEqual(set(payload["presets"].keys()), {"fast", "standard", "deep"})
        cache = self.home / ".codex" / "models_cache.json"
        cache.parent.mkdir()
        cache.write_text(json.dumps({"models": [{
            "slug": "my-model", "default_reasoning_level": "medium",
            "supported_reasoning_levels": [{"effort": "medium"}],
            "description": "A description.\nLonger details.", "extra": "hidden",
        }]}))
        code, output, _ = self.invoke("list-models", "--json")
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["models"], [{
            "slug": "my-model", "default_reasoning_level": "medium",
            "supported_reasoning_levels": [{"effort": "medium"}], "description": "A description.",
        }])

    def test_dynamic_preset_resolution_adapts_to_new_models(self) -> None:
        cache = self.home / ".codex" / "models_cache.json"
        cache.parent.mkdir()
        cache.write_text(json.dumps({"models": [
            {"slug": "gpt-6-hidden", "priority": 0, "visibility": "hide", "description": "Fast, go-to model."},
            {"slug": "gpt-5.9-old", "priority": 0, "visibility": "list", "upgrade": {"model": "gpt-7.0-nova"}, "description": "Fast, go-to model."},
            {"slug": "gpt-7.0-nova", "priority": 1, "visibility": "list", "description": "Fast, go-to model for coding and everyday work."},
            {"slug": "gpt-7.0-apex", "priority": 2, "visibility": "list", "description": "Our most capable model for complex coding and professional work."},
            {"slug": "gpt-7.0-mini", "priority": 5, "visibility": "list", "description": "Fast and affordable model for easier tasks."},
        ]}))
        code, output, _ = self.invoke("list-models", "--json")
        self.assertEqual(code, 0)
        presets = json.loads(output)["presets"]
        self.assertEqual(presets["fast"], {"preset": "fast", "model": "gpt-7.0-mini", "default_effort": "medium"})
        self.assertEqual(presets["standard"], {"preset": "standard", "model": "gpt-7.0-nova", "default_effort": "high"})
        self.assertEqual(presets["deep"], {"preset": "deep", "model": "gpt-7.0-apex", "default_effort": "high"})

    def test_all_help_paths(self) -> None:
        for mode in (None, "doctor", "list-models", "execute", "review", "resume", "fork", "cleanup-worktree"):
            with self.subTest(mode=mode):
                code, stdout, stderr = self.invoke(*([mode] if mode else []), "--help")
                self.assertEqual((code, stderr), (0, ""))
                self.assertIn("usage:", stdout)


@unittest.skipUnless(shutil.which("git"), "Git is required for worktree tests")
class WorktreeTests(RunnerTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.linked = self.root / "linked checkout"
        self.git("init", "-b", "main")
        (self.workspace / ".gitignore").write_text("*.ignored\n")
        self.git("add", ".gitignore")
        self.git("-c", "user.name=Runner Test", "-c", "user.email=runner@example.test",
                 "-c", "commit.gpgsign=false", "commit", "-m", "Initial")
        self.git("worktree", "add", "-b", "linked", str(self.linked))

    def git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(self.workspace), *args],
            capture_output=True, text=True, check=check,
        )

    def test_refuses_main_and_unregistered_without_force(self) -> None:
        code, stdout, _ = self.invoke("cleanup-worktree", self.workspace, "--force", "--json")
        self.assertEqual(code, 2)
        self.assertFalse(json.loads(stdout)["ok"])
        self.assertTrue((self.workspace / ".git").is_dir())
        # Unregistered linked worktree requires --force
        code, stdout, _ = self.invoke("cleanup-worktree", self.linked, "--json")
        self.assertEqual(code, 2)
        self.assertIn("not created by codex_runner", json.loads(stdout)["error"])
        self.assertTrue(self.linked.is_dir())

    def test_dirty_or_ignored_requires_force_and_force_can_delete_branch(self) -> None:
        (self.linked / "secret.ignored").write_text("keep ignored")
        # Register worktree as runner-managed
        common_dir = Path(self.git("rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
        runner.write_worktree_record(common_dir, self.linked, {"branch": "linked"})
        code, stdout, _ = self.invoke("cleanup-worktree", self.linked, "--json")
        self.assertEqual(code, 2)
        self.assertIn("local or ignored changes", json.loads(stdout)["error"])
        self.assertTrue((self.linked / "secret.ignored").exists())

        code, stdout, _ = self.invoke("cleanup-worktree", self.linked, "--force", "--delete-branch", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout)["branch_deleted"], "linked")
        self.assertFalse(self.linked.exists())
        self.assertNotEqual(self.git("show-ref", "--verify", "refs/heads/linked", check=False).returncode, 0)

    def test_managed_execute_worktree_isolates_and_cleans_up(self) -> None:
        seen = {}
        real_run = subprocess.run

        def fake_codex_in_worktree(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if argv[0] == "git":
                return real_run(argv, **kwargs)
            seen["argv"] = argv
            seen["cwd"] = Path(kwargs["cwd"]).resolve()
            (seen["cwd"] / "feature.txt").write_text("implemented in worktree\n")
            kwargs["stdout"].write(b'{"type":"thread.started","thread_id":"wt-session"}\n')
            kwargs["stdout"].write(b'{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":5}}\n')
            Path(argv[argv.index("-o") + 1]).write_text("Done in worktree")
            return subprocess.CompletedProcess(argv, 0)

        codex_bin = self.root / "codex"
        with patch.object(runner, "resolve_codex_bin", return_value=str(codex_bin)), \
             patch.object(runner.subprocess, "run", side_effect=fake_codex_in_worktree), \
             patch.object(runner.tempfile, "gettempdir", return_value=str(self.root)):
            code, stdout, stderr = self.invoke(
                "execute", "--workspace", self.workspace, "--out", self.out,
                "--worktree", "--prompt", "implement", "--json-result",
            )
            self.assertEqual((code, stderr), (0, ""))
            payload = json.loads(stdout)
            wt_path = Path(payload["worktree_path"])
            self.assertEqual(seen["cwd"], wt_path)
            # Uses --ignore-user-config without Codex's conflicting --worktree flag
            self.assertIn("--ignore-user-config", seen["argv"])
            self.assertNotIn("--worktree", seen["argv"])
            self.assertIn("feature.txt", payload["git_status"])
            self.assertFalse((self.workspace / "feature.txt").exists())

            # Resume from original workspace routes automatically to wt_path and verifies binding
            code, _, _ = self.invoke(
                "resume", "--workspace", self.workspace, "--out", self.out, "--prompt", "polish",
            )
            self.assertEqual(code, 0)
            self.assertEqual(seen["cwd"], wt_path)

            # Registered clean worktree requires --force if dirty, succeeds once committed
            self.assertEqual(self.invoke("cleanup-worktree", wt_path, "--delete-branch")[0], 2)
            real_run(["git", "-C", str(wt_path), "add", "feature.txt"], check=True)
            real_run(["git", "-C", str(wt_path), "-c", "user.name=T", "-c", "user.email=t@e",
                      "-c", "commit.gpgsign=false", "commit", "-m", "feat"], check=True)
            code, stdout, _ = self.invoke("cleanup-worktree", wt_path, "--force", "--delete-branch", "--json")
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(stdout)["removed"])
            self.assertFalse(wt_path.exists())

    def test_deliberate_and_resume_read_only_round_persona(self) -> None:
        calls: list[list[str]] = []

        sample_turn = {
            "domain": "investing",
            "round": 1,
            "persona": "short_seller_risk",
            "stance": "Wait for gross margin confirmation before adding size.",
            "confidence": 0.62,
            "uncertainty_drivers": ["Q4 guidance not yet verified"],
            "key_assumptions": [
                {
                    "id": "A1",
                    "statement": "Valuation assumes 20% FCF growth",
                    "fragility": "high",
                    "evidence_type": "estimate",
                }
            ],
            "evidence_refs": ["F1"],
            "challenges": [],
            "concessions": [],
            "conditional_plan": "Pause additions unless FCF margin holds >= 18%.",
            "convergence_vote": "needs_rebuttal",
            "summary": "Bearish until margin floor is verified.",
        }

        real_run = subprocess.run

        def fake_codex(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
            if argv[0] == "git":
                return real_run(argv, **kwargs)
            calls.append(argv)
            kwargs["stdout"].write(b'{"type":"thread.started","thread_id":"debate-sess-1"}\n')
            kwargs["stdout"].write(b'{"type":"turn.completed","usage":{"input_tokens":50,"output_tokens":20}}\n')
            out_data = dict(sample_turn)
            if "resume" in argv:
                out_data["round"] = 2
                out_data["convergence_vote"] = "converged"
            Path(argv[argv.index("-o") + 1]).write_text(json.dumps(out_data), encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0)

        codex_bin = self.root / "codex"
        with patch.object(runner, "resolve_codex_bin", return_value=str(codex_bin)), \
             patch.object(runner.subprocess, "run", side_effect=fake_codex):
            code, stdout, stderr = self.invoke(
                "deliberate", "--workspace", self.workspace, "--out", self.out,
                "--prompt", "Round 1 blind draft", "--round", "1",
                "--persona", "short_seller_risk", "--structured", "--json-result",
            )
            self.assertEqual((code, stderr), (0, ""))
            payload = json.loads(stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["debate_round"], 1)
            self.assertEqual(payload["persona"], "short_seller_risk")
            self.assertIn("-s", calls[0])
            self.assertIn("read-only", calls[0])
            self.assertIn(runner.DELIBERATE_HEADER, calls[0])
            self.assertIn("debate.schema.json", calls[0][calls[0].index("--output-schema") + 1])

            code2, stdout2, stderr2 = self.invoke(
                "resume", "--workspace", self.workspace, "--out", self.out,
                "--read-only", "--prompt", "Round 2 delta",
                "--round", "2", "--persona", "short_seller_risk",
                "--schema", str(Path(runner.__file__).resolve().parent.parent / "resources" / "debate.schema.json"),
                "--structured", "--json-result",
            )
            self.assertEqual((code2, stderr2), (0, ""))
            payload2 = json.loads(stdout2)
            self.assertTrue(payload2["ok"])
            self.assertEqual(payload2["debate_round"], 2)
            self.assertEqual(payload2["persona"], "short_seller_risk")
            self.assertIn("read-only", calls[1])


if __name__ == "__main__":
    unittest.main()
