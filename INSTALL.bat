@echo off
REM ============================================================
REM   SENTINEL - setup. Double-click ONCE. That's all.
REM   v3.3 (Sentinel 1.12.2, Dec 15 2026): ONE Yes/No box lists what gets installed, then no more questions.
REM   v3.2: one run, updates ON, pinned pieces, starts itself;
REM   every step checked and written to a log (v3 said ALL SET once without having copied anything).
REM   Installs into %LOCALAPPDATA%\Sentinel for this Windows user only. No admin needed.
REM ============================================================
title Sentinel Setup
setlocal EnableExtensions
cd /d "%~dp0"
color 0A
set "DEST=%LOCALAPPDATA%\Sentinel"
set "BEAT=%LOCALAPPDATA%\Lkey\Sentinel\heartbeat.json"
set "LOG=%TEMP%\Sentinel_install_log.txt"
> "%LOG%" echo Sentinel setup log %DATE% %TIME% user=%USERNAME% from=%~dp0 cwd=%CD% dest=%DEST%
set /p SRCVER=<"%~dp0VERSION"
>>"%LOG%" echo source VERSION=%SRCVER%
echo.
echo    ================================================
echo      SENTINEL - protecting this computer
echo    ================================================
echo.
echo    One question first (what gets installed), then about 2 to 5 minutes.
echo.

REM ---------- 0. is Sentinel already running? it must be quit first ----------
:checkrunning
REM  v3.2: asks Windows whether Sentinel's own single-copy lock is held (the heartbeat can be 30+ s apart,
REM  so v3.1's 15 s heartbeat test missed a running copy on Dec 15 10:35 and the new one stepped aside)
powershell -NoProfile -Command "$m=$null; if([System.Threading.Mutex]::TryOpenExisting('Lkey.Sentinel.SingleInstance',[ref]$m)){$m.Dispose(); exit 1}else{exit 0}" >nul 2>nul
if errorlevel 1 goto :isrunning
>>"%LOG%" echo no Sentinel running

REM ---------- 1. find Python 3.12, 3.13 or 3.14 (the pieces are made for these) ----------
call :findpy
set "NEEDPY=0"
if not defined PY set "NEEDPY=1"

REM ---------- the one question, like any professional installer: what will be added, Yes or No ----------
powershell -NoProfile -Command "Add-Type -AssemblyName PresentationFramework; $l=@('Sentinel will install for this Windows user only (no admin needed):','',' - Sentinel itself (small).'); if($env:NEEDPY -eq '1'){$l+=' - Python 3.12, the free program Sentinel runs on (installed by Windows from the Python Software Foundation; licence: python.org/psf/license).'}; $l+=' - A few small free helper parts it needs (psutil, pystray, pillow, nvidia-ml-py, cryptography, pywin32), each checked against its fingerprint.'; $l+=''; $l+='Sentinel then starts, and starts again by itself when you sign in.'; $l+=''; $l+='By clicking Yes you agree to install these, including their free licences. Install now?'; $r=[System.Windows.MessageBox]::Show(($l -join [Environment]::NewLine),'Sentinel Setup','YesNo','Question'); if($r -eq 'Yes'){exit 0}else{exit 1}"
if errorlevel 1 goto :declined
>>"%LOG%" echo user said Yes (needs Python: %NEEDPY%)

if defined PY goto :havepy
echo    [1/5] Getting Python (the free program Sentinel runs on)...
where winget >nul 2>nul
if errorlevel 1 goto :nowinget
REM  she already said Yes in the box above, so Windows is not asked to stop and ask again
winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements >>"%LOG%" 2>&1
call :findpy
if defined PY goto :havepy
goto :nowinget

:havepy
echo    [1/5] Python found: %PY%

REM ---------- 2. copy Sentinel to its own folder ----------
echo    [2/5] Copying Sentinel to %DEST% ...
if not exist "%DEST%" mkdir "%DEST%"
for %%F in (INSTALL.bat lkey_sentinel.py sentinel_updater.py sentinel_fixes.py VERSION sentinel_release_key.pub LKEY_SENTINEL.ico requirements-lock.txt README.md) do (
    >>"%LOG%" echo copy %%F
    copy /y "%~dp0%%F" "%DEST%\" >>"%LOG%" 2>&1
)
if not exist "%DEST%\lkey_sentinel.py" goto :copyfail
if not exist "%DEST%\sentinel_release_key.pub" goto :copyfail
REM  proof, not hope: the copied files must be byte-for-byte the new ones
fc /b "%~dp0lkey_sentinel.py" "%DEST%\lkey_sentinel.py" >nul 2>&1 || goto :copyfail
fc /b "%~dp0sentinel_updater.py" "%DEST%\sentinel_updater.py" >nul 2>&1 || goto :copyfail
fc /b "%~dp0VERSION" "%DEST%\VERSION" >nul 2>&1 || goto :copyfail
fc /b "%~dp0INSTALL.bat" "%DEST%\INSTALL.bat" >nul 2>&1 || goto :copyfail
>>"%LOG%" echo copy verified
REM  INSTALL.bat inside the folder marks it as THE installed copy: only that copy sets "start when I sign in"

REM ---------- 3. the pieces it needs, each checked against its fingerprint ----------
echo    [3/5] Adding the small pieces it needs (checked, this user only)...
"%PY%" -m pip --version >nul 2>nul
if errorlevel 1 "%PY%" -m ensurepip --user >nul 2>nul
"%PY%" -m pip install --user --quiet --disable-pip-version-check --require-hashes --only-binary=:all: -r "%~dp0requirements-lock.txt" >>"%LOG%" 2>&1
if errorlevel 1 "%PY%" -m pip install --user --disable-pip-version-check --require-hashes --only-binary=:all: -r "%~dp0requirements-lock.txt"
REM  honesty gate: nothing says ALL SET unless every piece really loads (cryptography = safe updates ON)
"%PY%" -c "import psutil, pystray, PIL, pynvml, cryptography" >>"%LOG%" 2>&1
if errorlevel 1 goto :pipfail
>>"%LOG%" echo pieces load with %PY%

REM ---------- 4. the start file and the desktop icon (both use THIS Python) ----------
echo    [4/5] Making the desktop icon...
set "PYW=%PY:python.exe=pythonw.exe%"
if not exist "%PYW%" set "PYW=%PY%"
> "%DEST%\START_SENTINEL.bat" (
    echo @echo off
    echo cd /d "%%~dp0"
    echo start "" "%PYW%" "%%~dp0lkey_sentinel.py" --tray
)
findstr /l /c:"%PYW%" "%DEST%\START_SENTINEL.bat" >nul 2>&1 || goto :startfilefail
>>"%LOG%" echo start file names %PYW%
powershell -NoProfile -Command "$w=New-Object -ComObject WScript.Shell; $s=$w.CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Sentinel.lnk'); $s.TargetPath='%DEST%\START_SENTINEL.bat'; $s.WorkingDirectory='%DEST%'; $s.IconLocation='%DEST%\LKEY_SENTINEL.ico'; $s.WindowStyle=7; $s.Save()" >nul 2>nul

REM ---------- 5. start it, and only say ALL SET once it is really watching ----------
echo    [5/5] Starting Sentinel...
start "" "%PYW%" "%DEST%\lkey_sentinel.py" --tray
REM  ALL SET only when a heartbeat newer than this start says the NEW version is watching
powershell -NoProfile -Command "$p=$env:LOCALAPPDATA+'\Lkey\Sentinel\heartbeat.json'; $t=(Get-Date).AddSeconds(-5); for($i=0;$i -lt 45;$i++){ if((Test-Path $p) -and ((Get-Item $p).LastWriteTime -gt $t)){ $b=Get-Content $p -Raw | ConvertFrom-Json; if($b.version -eq '%SRCVER%'){exit 0} }; Start-Sleep 1 }; exit 1" >>"%LOG%" 2>&1
if errorlevel 1 goto :notstarted
>>"%LOG%" echo heartbeat fresh, version %SRCVER%: ALL SET
call :keeplog

echo.
echo    ================================================
echo      ALL SET. Sentinel is running and watching.
echo      - A Sentinel dot sits by the clock.
echo      - It starts by itself when you sign in.
echo      - Safe updates are ON: it only installs updates
echo        signed by its maker, and keeps a backup.
echo      - A "Sentinel" icon is on the desktop in case
echo        you ever quit it.
echo    ================================================
echo.
pause
exit /b 0

REM ================= helpers and plain-words problems =================
:findpy
set "PY="
for %%V in (312 313 314) do if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
if defined PY goto :eof
for %%V in (312 313 314) do if exist "%ProgramFiles%\Python%%V\python.exe" set "PY=%ProgramFiles%\Python%%V\python.exe"
goto :eof

:declined
>>"%LOG%" echo user said No: nothing installed
call :keeplog
echo    Setup stopped: nothing was installed or changed. You can run it again any time.
pause
exit /b 0

:isrunning
color 0E
echo    Sentinel is running right now. Please close it first:
echo      right-click the Sentinel dot near the clock, then Quit.
echo    Then press any key here and setup carries on.
pause >nul
color 0A
goto :checkrunning

:nowinget
color 0E
echo.
echo    Python could not be added automatically on this PC.
echo    Your web browser will open the Python download page:
echo      1. Find "Python 3.13" and click "Windows installer (64-bit)".
echo      2. Open the file it downloads.
echo      3. Tick "Add python.exe to PATH", then click "Install Now".
echo    When it says "Setup was successful", come back here
echo    and press any key. Setup carries on by itself.
start "" "https://www.python.org/downloads/windows/"
pause >nul
color 0A
call :findpy
if defined PY goto :havepy
color 0C
echo    [!] Still no Python 3.12 or newer found. Photograph this
echo        window and send it to Jamie. Nothing was changed.
pause
exit /b 1

:copyfail
>>"%LOG%" echo FAILED at copy
call :keeplog
color 0C
echo    [!] Sentinel's files could not be copied. Nothing else was changed.
echo        Make sure you unzipped the whole folder first, then try again.
echo        The setup log is here: %LOG%
pause
exit /b 1

:pipfail
>>"%LOG%" echo FAILED at pieces
call :keeplog
color 0C
echo    [!] The pieces Sentinel needs did not install. Usual causes: no
echo        internet, or an antivirus block. Nothing unverified was installed
echo        and nothing is broken: fix the connection and run this again.
pause
exit /b 1

:notstarted
>>"%LOG%" echo FAILED at start: no fresh heartbeat of version %SRCVER% in 45 s
call :keeplog
color 0E
echo    Sentinel is installed but did not start within 45 seconds.
echo    Double-click the Sentinel icon on the desktop. If no dot
echo    appears by the clock, photograph this window for Jamie.
pause
exit /b 1
:startfilefail
>>"%LOG%" echo FAILED writing START_SENTINEL.bat
call :keeplog
color 0C
echo    [!] Sentinel's start file could not be written. Photograph this window for Jamie.
pause
exit /b 1

:keeplog
REM  a copy of the log beside the kit, when the kit has a results folder (the test kits do)
if exist "%~dp0..\results\" copy /y "%LOG%" "%~dp0..\results\INSTALL_LOG_%USERNAME%.txt" >nul 2>&1
goto :eof
