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

Distribute the setup executable. It installs for the current user and registers an uninstaller.
Setup offers separate desktop and Start menu shortcut checkboxes. Both start unchecked
on every install. Leaving a box unchecked preserves any existing shortcut.
Python is included. Google
Chrome must be installed at `%ProgramFiles%\Google\Chrome\Application\chrome.exe`.
In **View → Browser Profiles**, click **Open** beside a session, sign in if needed, and close Chrome before searching.
**Active profile** selects the session for searches, downloads, and provider shortcuts.
Double-click a session name to rename it. Press Enter to save or Escape to cancel.
**Add session** creates and selects a separate Chrome profile. The profiles folder is the parent
of all sessions. Changing it switches folders without moving Chrome data or search history.
