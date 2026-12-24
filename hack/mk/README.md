The `Makefile` includes every `hack/mk/*.mk` file, so a new gate joins `make verify` without a `Makefile` edit.
Ship one file per gate, `hack/mk/<name>.mk`, with a `.PHONY` target `<name>` and the line `VERIFY_EXTRA += <name>`.
Unit tests need no target: `make rules` runs each `test_*.py` and `test_*.sh` in `hack/` and `tests/e2e/` (`hack/run_tests.py`).
