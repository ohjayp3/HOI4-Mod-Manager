@echo off
setlocal
title HOI4 Mod Manager

rem pushd instead of cd, so this also works from a network share.
set "PUSHED="
pushd "%~dp0" && set "PUSHED=1"
if not defined PUSHED goto nofolder

if not exist "hoi4_ugc.py" goto noscript

rem Find Python 3.8 or newer. "py" is the official Python launcher; "python"
rem may be the Microsoft Store placeholder or an old version, so test both.
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 8))" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 8))" >nul 2>&1 && set "PY=python"
if not defined PY goto nopython

set "EXTRA="
echo ============================================================
echo  Step 1: checking your mods - nothing is changed yet
echo ============================================================
%PY% hoi4_ugc.py --check %*
set "RC=%errorlevel%"
if "%RC%"=="2" goto usage
if "%RC%"=="3" goto noworkshop
if "%RC%"=="4" goto nomoddir
if "%RC%"=="5" goto failed
if "%RC%"=="0" goto menu
if "%RC%"=="1" goto menu
goto failed

:nomoddir
echo.
echo Your HOI4 mod folder does not exist yet. Usually that means the
echo game launcher has never been started on this PC, or the folder
echo shown above is not the right one.
echo.
choice /c YN /n /m "Create that folder and continue? Press Y or N: "
set "ANS=%errorlevel%"
if not "%ANS%"=="1" goto end
set "EXTRA=--create-mod-dir"

:menu
echo.
echo ============================================================
echo  Step 2: what would you like to do?
echo ============================================================
echo   [Y] Create / update the ugc files
echo   [P] Same as Y, and also remove ugc files for mods whose folder
echo       is gone - unsubscribed mods. A backup copy is kept.
echo   [N] Do nothing and close
echo.
choice /c YPN /n /m "Press Y, P or N: "
set "ANS=%errorlevel%"
if "%ANS%"=="1" goto apply
if "%ANS%"=="2" goto prune
goto end

:apply
echo.
%PY% hoi4_ugc.py --brief %EXTRA% %*
set "RC=%errorlevel%"
goto done

:prune
echo.
%PY% hoi4_ugc.py --brief --prune %EXTRA% %*
set "RC=%errorlevel%"
goto done

:done
echo.
if not "%RC%"=="0" goto donebad
echo Finished. Open the Paradox launcher to see your mods.
goto end

:donebad
echo Finished, but something went wrong. Read the messages above.
goto end

:usage
echo.
echo The options given to this file were not understood - see the message
echo above. If you made a shortcut with extra options, check them;
echo README.md lists the options you can use.
goto end

:noworkshop
echo.
echo HOI4 Mod Manager could not find your HOI4 workshop folder.
echo See README.md for how to pass it with --workshop-dir.
goto end

:failed
echo.
echo HOI4 Mod Manager stopped before finishing - see the message above.
echo No files were changed after that point.
goto end

:nofolder
echo Could not open the folder this file is in:
echo   "%~dp0"
goto end

:noscript
echo Could not find hoi4_ugc.py next to this file.
echo.
echo If you opened this from inside the ZIP file, extract the ZIP first:
echo right-click the ZIP, choose "Extract All", then run this file from
echo the extracted folder.
goto end

:nopython
echo Python 3.8 or newer was not found on this computer.
echo.
echo 1. Download it from https://www.python.org/downloads/
echo 2. During setup, tick "Add python.exe to PATH".
echo 3. Then double-click this file again.

:end
echo.
pause
if defined PUSHED popd
endlocal
