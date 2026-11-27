@echo off
setlocal
title HOI4 Workshop Checker
rem Run from the folder this file is in, so hoi4_ugc.py is found.
cd /d "%~dp0"

if not exist "hoi4_ugc.py" (
    echo Could not find hoi4_ugc.py next to this file.
    echo Keep "Run HOI4 Workshop Checker.bat" in the same folder as hoi4_ugc.py.
    goto end
)

rem Find Python. "py" is the official Python launcher; "python" may be the
rem Microsoft Store placeholder, so check that it actually runs.
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY python --version >nul 2>&1 && set "PY=python"
if not defined PY goto nopython

echo ============================================================
echo  Step 1: checking your mods (nothing is changed yet)
echo ============================================================
%PY% hoi4_ugc.py --check %*
if errorlevel 2 (
    echo.
    echo The checker could not find your HOI4 workshop folder.
    echo See README.md for how to pass it with --workshop-dir.
    goto end
)

echo.
echo ============================================================
echo  Step 2: what would you like to do?
echo ============================================================
echo   [Y] Create / update the ugc files
echo   [P] Create / update, and also remove ugc files for mods
echo       whose folder no longer exists (unsubscribed mods)
echo   [N] Do nothing and close
echo.
choice /c YPN /n /m "Press Y, P or N: "
if errorlevel 3 goto end
if errorlevel 2 goto prune

echo.
%PY% hoi4_ugc.py %*
goto done

:prune
echo.
%PY% hoi4_ugc.py --prune %*
goto done

:done
echo.
echo Finished. Open the Paradox launcher to see your mods.
goto end

:nopython
echo Python 3 was not found on this computer.
echo.
echo 1. Download it from https://www.python.org/downloads/
echo 2. During setup, tick "Add python.exe to PATH".
echo 3. Then double-click this file again.

:end
echo.
pause
endlocal
