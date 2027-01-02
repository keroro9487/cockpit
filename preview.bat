@echo off
rem Runs this worktree's code beside the app in daily use, with state of its own and the main checkout's .venv.
setlocal
for /f "delims=" %%d in ('git -C "%~dp0." rev-parse "--path-format=absolute" --git-common-dir') do set "MAIN=%%d\.."
set "WORKTREE_COCKPIT_PREVIEW=1"
"%MAIN%\.venv\Scripts\python.exe" "%~dp0worktree_cockpit" %*
