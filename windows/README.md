# Windows installer

Build on 64-bit Windows with x64 Python 3.12 or 3.13, uv, and Inno Setup 6.3 or
later in the 6.x series. Install Inno Setup for the current user in
`%LOCALAPPDATA%\Programs\Inno Setup 6`.

Run from the repository root.

```powershell
uv run --locked --group build python windows/build.py
```

PyInstaller builds the application and worker in `dist\ImageGopher`. Inno Setup
packages that directory as `dist\ImageGopher-<version>-Setup.exe` using the
version in `pyproject.toml`. Rebuilding replaces the generated application directory.

Distribute the setup executable. It installs for the current user, creates a
Start menu shortcut, and registers an uninstaller. Python is included. Google
Chrome must be installed at `%ProgramFiles%\Google\Chrome\Application\chrome.exe`.
Use **Settings → Open Chrome** to initialize the browser profile before searching.
