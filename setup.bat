@echo off
rem Creates .venv and installs everything Worktree Cockpit needs.
cd /d "%~dp0"
if not exist .venv (
    where py >nul 2>nul && (py -3 -m venv .venv) || (python -m venv .venv)
)
.venv\Scripts\python -c "import sys; sys.exit(sys.version_info < (3, 10))" || (echo Python 3.10 or newer is required. Delete .venv after installing it. & exit /b 1)
.venv\Scripts\python -m pip install -r requirements.txt || exit /b 1
call npm install || exit /b 1
where git >nul 2>nul || echo Note: git is not on PATH. Install Git for Windows.
where claude >nul 2>nul || echo Note: claude is not on PATH. Install Claude Code first.
echo Done. Start the app with run.bat
