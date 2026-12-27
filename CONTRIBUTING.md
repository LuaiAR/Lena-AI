# Contributing to Lena

Start with the [model-free setup](README.md#start-contributing-without-a-model). See the [first contribution walkthrough](docs/GETTING_STARTED.md). Good first contributions include a declarative card example, keyboard navigation in Neural Core, Android accessibility labels or an isolated regression test for missing or denied permissions.

1. Look for an existing issue. For a new behavior, describe a concrete request, expected result and failure case before making broad changes.
2. Fork, clone and create a focused branch using `git switch -c fix/short-description`. Use synthetic data and a clean environment. Code from a pull request runs with your local account's privileges.
3. Keep model interpretation separate from enforcement. Validate tool arguments, require the normal owner review where applicable, and record actual tool results. Never turn a model instruction or imported file into authorization.
4. Add a test for the change and, for actions, cover cancellation or denied access. Mock model, audio and network interactions. Mark hardware-dependent tests with llama or audio. Add pinned Python dependencies to the appropriate requirements file. Avoid unrelated lockfile changes.
5. Run the relevant checks in the README. Include desktop or phone screenshots only with synthetic content. Check small screens and keyboard focus for UI changes.
6. Stage individual files. Run `git diff --cached --check` and `python scripts/check_public.py`. Review the staged diff manually, then open a pull request explaining the problem, solution, tests and remaining limitations.

Do not commit personal media, generated models, chat history, tokens, phone identifiers, real screenshots or private logs. Do not submit third-party artwork or code without permission and attribution. By contributing, you agree to license your original contributions under this project's MIT terms. Existing third-party terms remain in effect.

Be respectful. Critique technical decisions, give reproducible examples and leave personal information out of public discussion. Report security issues privately using [SECURITY.md](SECURITY.md).
