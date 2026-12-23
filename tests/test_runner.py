"""Tests for scripts/workflow. Run with `just test`.

Each case is a throwaway git project and a stand-in for herdr whose Claude
sessions do what the skills would do to the files. No herdr, no Claude.
"""

import contextlib
import importlib.machinery
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "workflow"
sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader("workflow_runner", str(SCRIPT))
runner = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(runner)

ROADMAP = "# Roadmap\n\n- [x] 1. Parser - read a file\n- [ ] 2. CLI - run it\n- [ ] 3. Docs - explain it\n\n## Backlog\n- colour\n"
PLAN = ".planning/phase-02-cli.md"


def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()


def commit(message):
    git("add", "-A")
    git("commit", "-q", "--allow-empty", "-m", message)


def write_plan(phase=2, slug="cli"):
    Path(f".planning/phase-{phase:02}-{slug}.md").write_text(f"# Phase {phase}\n\nBase:\n\n## Tasks\n- [ ] 1. Do it\n")


def start_build(phase=2, slug="cli"):
    base = git("rev-parse", "--short", "HEAD")
    git("checkout", "-q", "-b", f"phase/{phase:02}-{slug}")
    plan = Path(f".planning/phase-{phase:02}-{slug}.md")
    plan.write_text(plan.read_text().replace("Base:", f"Base: {base}"))
    commit("start")


def close_out(phase=2, slug="cli"):
    roadmap = Path(".planning/ROADMAP.md")
    roadmap.write_text(roadmap.read_text().replace(f"- [ ] {phase}.", f"- [x] {phase}."))
    Path(f".planning/phase-{phase:02}-{slug}.md").unlink()
    commit("close out")


def merge(phase=2, slug="cli"):
    git("checkout", "-q", "main")
    git("merge", "-q", f"phase/{phase:02}-{slug}")


class FakeHerdr:
    """Plays each session's script: a list of (status, action), one per look at it."""

    def __init__(self, scripts, open_agents=()):
        self.scripts = {command: list(steps) for command, steps in scripts.items()}
        self.agents = {agent["pane_id"]: dict(agent) for agent in open_agents}
        self.playing = {}
        self.prompts, self.notes, self.starts = [], [], []
        self.enters_missed = 0  # how often the session ignores Enter after a prompt
        self.screen = "❯ \n"
        self.keys = []

    def __call__(self, *args):
        return getattr(self, f"{args[0]}_{args[1]}".replace("-", "_"))(*args[2:])

    def tab_create(self, *args):
        number = len(self.starts) + 10
        return {"tab": {"tab_id": f"w1:t{number}"}, "root_pane": {"pane_id": f"w1:p{number}"}}

    def agent_list(self):
        return {"agents": list(self.agents.values())}

    def agent_start(self, name, *args):
        pane = args[args.index("--pane") + 1]
        self.starts.append((name, args[args.index("--") + 1:]))
        self.agents[pane] = {"name": name, "pane_id": pane, "agent_status": "idle", "cwd": os.getcwd()}

    def agent_prompt(self, pane, text):
        self.prompts.append(text)
        if self.enters_missed:
            self.screen = f"❯ {text}\n"
        else:
            self.playing[pane] = self.scripts[text]

    def agent_read(self, pane, *args):
        return self.screen

    def agent_send_keys(self, pane, key):
        self.keys.append(key)
        self.enters_missed -= 1
        if not self.enters_missed:
            self.playing[pane], self.screen = self.scripts[self.prompts[-1]], "❯ \n"

    def agent_get(self, pane):
        steps = self.playing.setdefault(pane, [])
        status, action = steps.pop(0) if steps else ("idle", None)
        if action:
            action()
        if status is None:
            raise runner.HerdrError("agent_not_found", "gone")
        return {"agent": {"agent_status": status}}

    def notification_show(self, title, *args):
        self.notes.append((title, args[args.index("--body") + 1]))


class RunnerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(folder.name)
        git("init", "-q", "-b", "main", ".")
        git("config", "user.email", "test@example.com")
        git("config", "user.name", "test")
        Path(".planning").mkdir()
        Path(".planning/ROADMAP.md").write_text(ROADMAP)
        commit("roadmap")

    def run_with(self, herdr, *argv, looks=200):
        """Run main() against the fake, on a clock that only sleep() moves."""
        clock = [0.0]

        def sleep(seconds):
            clock[0] += seconds
            if clock[0] > looks * runner.POLL:
                raise KeyboardInterrupt  # what a user does to a run that waits for them

        env = {"HERDR_ENV": "1", "HERDR_WORKSPACE_ID": "w1"}
        self.out = io.StringIO()
        with (mock.patch.object(runner, "herdr", herdr), mock.patch.dict(os.environ, env),
              mock.patch.object(runner.time, "sleep", sleep),
              mock.patch.object(runner.time, "monotonic", lambda: clock[0]),
              mock.patch.object(runner.shutil, "which", lambda program: program),
              contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out)):
            return runner.main(list(argv))

    def plan_and_build(self, phase=2, slug="cli"):
        return {
            f"/workflow:plan {phase}": [
                ("working", lambda: write_plan(phase, slug)), ("blocked", None), ("working", lambda: commit("plan"))],
            "/workflow:build": [
                ("working", lambda: start_build(phase, slug)), ("working", lambda: close_out(phase, slug)),
                ("working", lambda: merge(phase, slug))],
        }

    # The whole loop

    def test_one_phase_by_default(self):
        herdr = FakeHerdr(self.plan_and_build())
        self.assertEqual(self.run_with(herdr), 0, self.out)
        self.assertEqual(herdr.prompts, ["/workflow:plan 2", "/workflow:build"])
        self.assertEqual(herdr.notes, [("workflow", "built 1 phase, the limit for this run; phase 3 is next")])
        self.assertIn("plan-2: waiting for your answer", self.out.getvalue())

    def test_runs_to_the_end_of_the_roadmap(self):
        class TwoPhases(FakeHerdr):
            def agent_prompt(self, pane, text):
                if text == "/workflow:plan 3":
                    self.scripts.update(later)
                super().agent_prompt(pane, text)

        later = self.plan_and_build(3, "docs")
        herdr = TwoPhases(self.plan_and_build())
        self.assertEqual(self.run_with(herdr, "--max-phases", "0"), 0, self.out)
        self.assertEqual(herdr.prompts, ["/workflow:plan 2", "/workflow:build", "/workflow:plan 3", "/workflow:build"])
        self.assertEqual(herdr.notes, [("workflow", "every phase in the roadmap is done")])

    def test_what_a_session_is_started_with(self):
        herdr = FakeHerdr(self.plan_and_build())
        self.run_with(herdr, "--", "--permission-mode", "auto")
        (plan, plan_args), (build, build_args) = herdr.starts
        self.assertRegex(plan, r"^plan-2-[a-z0-9]+$")
        self.assertRegex(build, r"^build-2-[a-z0-9]+$")
        self.assertEqual(plan_args[4:], ("--model", "opus", "--effort", "high", "--permission-mode", "auto"))
        self.assertEqual(build_args[4:], ("--model", "opus", "--effort", "medium", "--permission-mode", "auto"))
        self.assertEqual(plan_args[:2], ("--plugin-dir", str(SCRIPT.parent.parent)))
        self.assertIn("local branch `main`", Path(plan_args[3]).read_text())

    def test_model_and_effort_are_set_per_step(self):
        herdr = FakeHerdr(self.plan_and_build())
        self.run_with(herdr, "--plan-model", "fable", "--plan-effort", "max",
                      "--build-model", "sonnet", "--build-effort", "low")
        (_, plan_args), (_, build_args) = herdr.starts
        self.assertEqual(plan_args[4:], ("--model", "fable", "--effort", "max"))
        self.assertEqual(build_args[4:], ("--model", "sonnet", "--effort", "low"))

    # Not moving on too early

    def test_an_idle_session_with_an_uncommitted_plan_calls_the_user_once(self):
        herdr = FakeHerdr({"/workflow:plan 2": [("working", write_plan)]})
        self.assertEqual(self.run_with(herdr), 130)
        self.assertEqual(herdr.prompts, ["/workflow:plan 2"])
        self.assertEqual(herdr.notes, [("plan-2", "Claude stopped but the step is not finished; look at its tab")])

    def test_an_unmerged_phase_calls_the_user_and_then_carries_on(self):
        scripts = self.plan_and_build()
        scripts["/workflow:build"][2:] = [("idle", None)] * 60 + [("working", merge)]
        herdr = FakeHerdr(scripts)
        self.assertEqual(self.run_with(herdr), 0, self.out)
        self.assertEqual(herdr.notes[0], ("build-2", "Claude stopped but 'phase/02-cli' is not merged; look at its tab"))
        self.assertEqual(len(herdr.notes), 2)

    def test_a_finished_step_waits_for_its_session_to_go_idle(self):
        scripts = self.plan_and_build()
        scripts["/workflow:plan 2"] += [("working", None)] * 3 + [("idle", None), ("working", None)]
        herdr = FakeHerdr(scripts)
        herdr.agent_prompt = lambda pane, text: (
            self.assertFalse(text == "/workflow:build" and herdr.scripts["/workflow:plan 2"], "build began too early"),
            FakeHerdr.agent_prompt(herdr, pane, text))
        self.assertEqual(self.run_with(herdr), 0, self.out)

    def test_a_session_that_ends_early_stops_the_run(self):
        herdr = FakeHerdr({"/workflow:plan 2": [("working", None), (None, None)]})
        self.assertEqual(self.run_with(herdr), 1)
        self.assertEqual(herdr.notes, [("workflow stopped", "plan-2: its Claude session ended before the step was finished")])

    def test_presses_enter_again_if_claude_missed_it(self):
        herdr = FakeHerdr(self.plan_and_build())
        herdr.enters_missed = 2
        self.assertEqual(self.run_with(herdr), 0, self.out)
        self.assertEqual(herdr.keys, ["enter", "enter"])
        self.assertEqual(herdr.prompts, ["/workflow:plan 2", "/workflow:build"])

    def test_never_presses_enter_in_a_dialog(self):
        herdr = FakeHerdr({"/workflow:plan 2": []})
        herdr.screen = "❯ /workflow:plan 2\n Allow this?\n ❯ 1. Yes\n   2. No\n"
        self.assertEqual(self.run_with(herdr), 130)
        self.assertEqual(herdr.keys, [])

    # Starting again

    def test_picks_up_a_session_that_is_still_working(self):
        write_plan()
        commit("plan")
        start_build()
        agent = {"name": "build-2-w1p7", "pane_id": "w1:p7", "tab_id": "w1:t7", "agent_status": "working", "cwd": os.getcwd()}
        herdr = FakeHerdr({}, [agent])
        herdr.playing["w1:p7"] = [("working", close_out), ("working", merge)]
        self.assertEqual(self.run_with(herdr), 0, self.out)
        self.assertEqual((herdr.starts, herdr.prompts), ([], []))

    def test_leaves_another_projects_session_alone(self):
        agent = {"name": "plan-2-w9p1", "pane_id": "w9:p1", "tab_id": "w9:t1", "agent_status": "working", "cwd": "/elsewhere"}
        herdr = FakeHerdr(self.plan_and_build(), [agent])
        self.assertEqual(self.run_with(herdr), 0, self.out)
        self.assertEqual(len(herdr.starts), 2)

    def test_resuming_on_the_phase_branch_finds_what_to_merge_into(self):
        write_plan()
        commit("plan")
        start_build()
        self.assertEqual(runner.merge_target(), "main")
        git("branch", "other", "main")
        with self.assertRaisesRegex(runner.Stop, "--into"):
            runner.merge_target()

    def test_only_one_run_per_checkout(self):
        with open(git("rev-parse", "--git-path", "workflow.lock"), "w") as lock:
            runner.fcntl.flock(lock, runner.fcntl.LOCK_EX)
            with self.assertRaisesRegex(SystemExit, "already running"):
                self.run_with(FakeHerdr({}))

    # Reading the project

    def test_positions(self):
        self.assertEqual(runner.position(), ("plan", 2, ""))
        write_plan()
        self.assertEqual(runner.position(), ("plan", 2, ""), "an uncommitted plan is not approved")
        commit("plan")
        self.assertEqual(runner.position(), ("build", 2, ""))
        start_build()
        self.assertEqual(runner.position(), ("build", 2, ""))
        git("checkout", "-q", "main")
        self.assertEqual(runner.position(), ("build", 2, ""), "started, seen from the base branch")
        git("checkout", "-q", "phase/02-cli")
        close_out()
        self.assertEqual(runner.position(), ("merge", 0, "phase/02-cli"))
        git("checkout", "-q", "main")
        self.assertEqual(runner.position(), ("merge", 2, "phase/02-cli"))
        merge()
        self.assertEqual(runner.position(), ("plan", 3, ""))

    def test_projects_it_cannot_run(self):
        write_plan()
        write_plan(3, "docs")
        with self.assertRaisesRegex(runner.Stop, "2 phase files"):
            runner.position()
        for plan in Path(".planning").glob("phase-*.md"):
            plan.unlink()
        Path(".planning/ROADMAP.md").write_text("# Roadmap\n\n## Phase 1\n")
        with self.assertRaisesRegex(runner.Stop, "no phase lines"):
            runner.position()
        Path(".planning/ROADMAP.md").unlink()
        with self.assertRaisesRegex(runner.Stop, "/workflow:init"):
            runner.position()

    def test_refuses_to_start_outside_herdr(self):
        env = {name: value for name, value in os.environ.items() if not name.startswith("HERDR_")}
        done = subprocess.run([SCRIPT], env=env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 1)
        self.assertIn("not running inside herdr", done.stderr)


if __name__ == "__main__":
    unittest.main()
