# Contributing

1. Branch from `main`: `feature/<what>` or `fix/<what>`. `main` only changes through a pull request.
2. `make install`, make your change, `make check`.
3. A change to the loop comes with a test that shows what is recorded and what is never sent.
4. A change to a prompt is a code change: say in the pull request what you saw the model do before and after.
5. Never make a guard rail depend on the prompt. If the model ignoring an instruction would be dangerous, the check belongs in code.
6. The `ci` and `security` checks must be green.

No secrets in the repository, in tests either. Tests make their own keys when they run, and never call a real model.
