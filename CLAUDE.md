# workflow

A Claude Code plugin: four slash-only skills and one `SessionStart` hook that
manage a project through files in its `.planning/` directory.

## Layout

- `skills/{init,plan,build,pause}/SKILL.md` - the workflow; each is a prompt that another Claude session reads
- `hooks/state.sh` - prints a managed project's position at session start; `hooks/hooks.json` registers it
- `scripts/workflow` - runs plan and build phase after phase, each step a Claude session in its own herdr tab
- `tests/test.sh` - runs the hook against throwaway projects and enforces the size budgets
- `tests/test_runner.py` - runs `scripts/workflow` against throwaway projects and a stand-in for herdr
- `.claude-plugin/` - plugin and marketplace manifests

## Verification

A change is done when `just check` passes (`just test` and `just validate`).
A change to a skill's wording also needs a real run: start
`claude --plugin-dir .` in a scratch project and invoke the skill. A change to
how `scripts/workflow` talks to herdr needs one too, in a named session
(`herdr --session <name>`), never the default one.

## Gotchas

- The skills, the hook and the runner share a file format: phase lines in `ROADMAP.md`
  (`- [ ] 2. Name - goal`), task lines in the phase file (the only checkboxes
  there), the `Base:` line, and the branch name derived from the phase file's
  name. Change the format in the skill templates, `hooks/state.sh`,
  `scripts/workflow` and both test files together.
- The runner moves on only when the files show a step is finished: a plan that is
  committed, a phase that is closed out and merged. herdr's status is read off
  the screen and can say `idle` too early.
- `UNATTENDED` in `scripts/workflow` overrides where `plan` and `build` wait for
  the user. Check it when either skill gains or loses a question.
- The runner is not in `bin/` because Claude Code puts a plugin's `bin/` on
  Claude's own PATH, and claude.ai will not install a plugin that has one.
- The finding prefixes (`Decided`, `Verified`, `Invalidated`, `Matters`) are
  spelled out in `init`, `plan` and `build`. Change them in all three.
- `init` and `plan` say to commit "on the current branch" because Claude Code
  tells a session on the default branch to branch before committing. Without
  those words a real run of `plan` committed the plan to a stray branch, where
  neither `build` nor the hook looks for it.
- Size is the product. Tests fail a skill over 4000 bytes or a status output
  over 700. Before adding a sentence, ask whether a current model would get
  it wrong without being told; if not, leave it out.
- Every skill keeps `disable-model-invocation: true`, so nothing is loaded
  into a session until the user asks.
- Do not restate what a project's own `CLAUDE.md` and hooks provide (commands,
  test rules, formatting, the gate). Refer to them as "the project's gate".
- `hooks/state.sh` is POSIX `sh` with no dependencies beyond git and coreutils,
  and must exit 0 whatever it finds.
