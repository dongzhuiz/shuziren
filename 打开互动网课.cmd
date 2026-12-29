@echo off
chcp 65001 >nul
cd /d "%~dp0"
setlocal
set "course_url=http://127.0.0.1:8899/courses"
call :ready
if not errorlevel 1 goto open
echo 正在启动本地互动网课平台…
if not exist ".venv\Scripts\python.exe" goto failed
powershell.exe -NoProfile -Command "Start-Process -FilePath '.\.venv\Scripts\python.exe' -ArgumentList 'app.py' -WorkingDirectory (Get-Location).Path -WindowStyle Hidden"
for /L %%i in (1,1,20) do (
    timeout /t 1 /nobreak >nul
    call :ready
    if not errorlevel 1 goto open
)
:failed
echo 启动失败，请检查项目中的 Python 环境以及 8899 端口。
pause
exit /b 1

:ready
curl.exe --noproxy "*" --silent --fail --max-time 2 "%course_url%" | findstr.exe /C:"ai-settings" >nul
exit /b %errorlevel%

:open
if /i "%~1"=="--check" exit /b 0
if exist "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" (
    start "" "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" "%course_url%"
) else (
    start "" "%course_url%"
)
