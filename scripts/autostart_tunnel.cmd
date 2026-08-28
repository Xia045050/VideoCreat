@echo off
rem ============================================
rem  Auto-start wrapper for VideoCreat frpc tunnel
rem  Tunnel 28880011 -> https://frp-boy.com:61198
rem  Skips if frpc for this tunnel is running
rem  Invoked by autostart_tunnel.vbs (hidden)
rem ============================================
wmic process where "name='frpc.exe'" get commandline 2>nul | findstr /c:"28880011" >nul 2>&1
if not errorlevel 1 exit /b 0
setlocal
call "%~dp0secret.cmd"
if "%NATFRP_TOKEN%"=="" exit /b 1
cd /d "%~dp0.."
"%~dp0frpc.exe" -f %NATFRP_TOKEN%:28880011 -n
