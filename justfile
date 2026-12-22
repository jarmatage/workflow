# Commands for working on the plugin. `just check` is the gate.

default:
    @just --list

# Test the session-start hook, the size budgets and the runner
test:
    sh tests/test.sh
    python3 tests/test_runner.py

# Validate the plugin and marketplace manifests
validate:
    claude plugin validate .

# Show what invoking each skill costs in context, in bytes
budget:
    @wc -c skills/*/SKILL.md

# The gate: everything that must pass before work is done
check: test validate
