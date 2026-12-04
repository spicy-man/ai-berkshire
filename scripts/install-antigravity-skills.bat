@echo off
setlocal EnableDelayedExpansion

for %%I in ("%~dp0..") do set "ROOT=%%~fI"

if "%~1"=="--global" (
  set "DEST=%USERPROFILE%\.gemini\config\skills"
  set "MODE=global"
) else (
  set "DEST=%ROOT%\.agents\skills"
  set "MODE=project"
)

where py >nul 2>nul
if %ERRORLEVEL%==0 (
  set "PY=py -3"
) else (
  set "PY=python"
)

%PY% "%ROOT%\scripts\sync-codex-skills.py"
if errorlevel 1 exit /b %ERRORLEVEL%

if not exist "%DEST%" mkdir "%DEST%"
if errorlevel 1 exit /b %ERRORLEVEL%

if "%MODE%"=="project" (
  for /d %%E in ("%DEST%\*") do (
    if not exist "%ROOT%\codex-skills\%%~nxE" (
      rmdir /s /q "%%~fE"
      if errorlevel 1 exit /b 1
    )
  )
)

for /d %%D in ("%ROOT%\codex-skills\*") do (
  if exist "%DEST%\%%~nxD" rmdir /s /q "%DEST%\%%~nxD"
  if errorlevel 1 exit /b 1
  xcopy "%%~fD" "%DEST%\%%~nxD\" /E /I /Y >nul
  if errorlevel 1 exit /b 1
)

echo Installed Antigravity skills to %DEST%
if "%MODE%"=="global" (
  echo Mode: Global - ~/.gemini/config/skills
) else (
  echo Mode: Project - .agents/skills
  echo Tip: Run ".\scripts\install-antigravity-skills.bat --global" for global installation across all projects.
)
