@echo off
REM ============================================================
REM   SENTINEL - setup. Double-click ONCE. That's all.
REM   v4 (Dec 17 2026): Sentinel brings its OWN private Python (from our GitHub release, fingerprint pinned).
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
>> "%LOG%" echo. & >> "%LOG%" echo Sentinel setup log %DATE% %TIME% user=%USERNAME% from=%~dp0 cwd=%CD% dest=%DEST%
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
>>"%LOG%" echo %TIME% no Sentinel running

REM ---------- 1. Sentinel's OWN private Python (v4): one signed-off file from our GitHub release ----------
REM  No separate Python install, no winget, no website. The file must match the fingerprint pinned here,
REM  or it is thrown away and nothing is used. Downloaded with Windows' own curl (a shielded PC blocks PowerShell).
set "PYURL=https://github.com/Rouxster-Enterprise/Sentinel/releases/download/sentinel-python-3.12.16/SentinelPython-win64.zip"
set "PYSHA=e9c656fc2e7f37e232df564b70c88333a2be049bdc62887d7e45d9601600127a"
set "PRIVATE=0"
set "PY="
if exist "%DEST%\python\pythonw.exe" if exist "%DEST%\python\.sha_%PYSHA%" (
    set "PY=%DEST%\python\python.exe"
    set "PRIVATE=1"
)

REM ---------- the one question, like any professional installer: what will be added, Yes or No ----------
powershell -NoProfile -Command "Add-Type -AssemblyName PresentationFramework; $l=@('Sentinel will install for this Windows user only (no admin needed):','',' - Sentinel itself (small).'); if($env:PRIVATE -ne '1'){$l+=' - Sentinel''s own private copy of Python with its helper parts (a 59 MB download from Rouxster Enterprise''s GitHub, checked by its fingerprint). It lives inside Sentinel''s folder; nothing else on this PC changes. Python''s free licence is included.'}; $l+=''; $l+='Sentinel then starts, and starts again by itself when you sign in.'; $l+=''; $l+='By clicking Yes you agree to install these, including their free licences. Install now?'; $r=[System.Windows.MessageBox]::Show(($l -join [Environment]::NewLine),'Sentinel Setup','YesNo','Question'); if($r -eq 'Yes'){exit 0}else{exit 1}"
if errorlevel 1 goto :declined
>>"%LOG%" echo %TIME% user said Yes (private Python already here: %PRIVATE%)
if "%PRIVATE%"=="1" goto :havepy

echo    [1/5] Getting Sentinel's private Python (59 MB, checked)...
if not exist "%DEST%" mkdir "%DEST%"
set "PYZIP=%TEMP%\SentinelPython-win64.zip"
if exist "%PYZIP%" del /q "%PYZIP%" >nul 2>&1
"%SystemRoot%\System32\curl.exe" -L --fail --silent --show-error --retry 2 -o "%PYZIP%" "%PYURL%" >>"%LOG%" 2>&1
if not exist "%PYZIP%" goto :pydownfail
for /f %%H in ('powershell -NoProfile -Command "(Get-FileHash -Algorithm SHA256 -LiteralPath $env:PYZIP).Hash.ToLower()"') do set "GOTSHA=%%H"
>>"%LOG%" echo private Python download sha256=%GOTSHA%
if /i not "%GOTSHA%"=="%PYSHA%" goto :pyshafail
if exist "%DEST%\_pynew" rmdir /s /q "%DEST%\_pynew"
mkdir "%DEST%\_pynew"
"%SystemRoot%\System32\tar.exe" -xf "%PYZIP%" -C "%DEST%\_pynew" >>"%LOG%" 2>&1
if not exist "%DEST%\_pynew\python\pythonw.exe" goto :pyunpackfail
if exist "%DEST%\python.old" rmdir /s /q "%DEST%\python.old"
if exist "%DEST%\python" ren "%DEST%\python" python.old
REM  if the old folder could not be moved aside, stop (move would otherwise nest the new one inside it)
if exist "%DEST%\python" goto :pyunpackfail
move "%DEST%\_pynew\python" "%DEST%\python" >>"%LOG%" 2>&1
rmdir /s /q "%DEST%\_pynew" >nul 2>&1
del /q "%PYZIP%" >nul 2>&1
> "%DEST%\python\.sha_%PYSHA%" echo %PYURL%
if not exist "%DEST%\python\python.exe" goto :pyunpackfail
set "PY=%DEST%\python\python.exe"
set "PRIVATE=1"
>>"%LOG%" echo private Python unpacked and checked

:havepy
echo    [1/5] Python ready: %PY%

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
echo    [3/5] Checking the pieces Sentinel needs...
REM  v4: the pieces come already inside the private Python (built and checked against requirements-lock.txt)
REM  honesty gate: nothing says ALL SET unless every piece really loads (cryptography = safe updates ON)
"%PY%" -s -c "import psutil, pystray, PIL, pynvml, cryptography, tkinter" >>"%LOG%" 2>&1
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
>>"%LOG%" echo %TIME% heartbeat fresh, version %SRCVER%: ALL SET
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
:pydownfail
>>"%LOG%" echo FAILED: private Python download
call :keeplog
color 0C
echo    [!] Sentinel's private Python could not be downloaded. Check the internet
echo        connection, then run this setup again. Nothing was changed.
pause
exit /b 1

:pyshafail
>>"%LOG%" echo FAILED: private Python fingerprint mismatch (got %GOTSHA%)
del /q "%PYZIP%" >nul 2>&1
call :keeplog
color 0C
echo    [!] The downloaded Python did not match its fingerprint, so it was thrown away.
echo        Nothing was installed. Photograph this window for Jamie.
pause
exit /b 1

:pyunpackfail
>>"%LOG%" echo FAILED: private Python unpack
call :keeplog
color 0C
echo    [!] Sentinel's private Python could not be unpacked. Photograph this window for Jamie.
pause
exit /b 1

:declined
>>"%LOG%" echo user said No: nothing installed
call :keeplog
echo    Setup stopped: nothing was installed or changed. You can run it again any time.
pause
exit /b 0

:isrunning
>>"%LOG%" echo %TIME% Sentinel was running: asked to quit it first
color 0E
echo    Sentinel is running right now. Please close it first:
echo      right-click the Sentinel dot near the clock, then Quit.
echo    Then press any key here and setup carries on.
pause >nul
color 0A
goto :checkrunning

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
echo    [!] Sentinel's private Python is missing a piece. Nothing is broken.
echo        Run this setup again; if it still fails, photograph this window for Jamie.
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
