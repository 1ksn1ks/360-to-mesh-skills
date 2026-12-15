# support-contact-verify

Result: PASS (exit code 0) for python tests/test_support.py on main b45cff5 (the 4x4 upright-camera fix).

- PASS lines: 72, FAIL lines: 0.
- Python 3.12.16 in a venv with requirements.txt + ruff + open3d, as the CI job installs; full list in pip-freeze.txt.
- Earlier run on support-contact-fix 7098299 (support-contact-fix-log) crashed in upright() at c2w[:, 0]: could not broadcast (3,) into (4,).
- Report only: no code, test or threshold was changed.

Full output: output.txt.
