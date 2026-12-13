---
name: build-this
description: Build ImageGopher's Windows installer when the user asks to build this project or create a setup executable.
---

# Build This

1. From the project root, run `uv run --locked --group build python windows/build.py`.
2. After a successful build, verify `dist/ImageGopher-<version>-Setup.exe` using the version in `pyproject.toml` and link to the installer.
