@echo off
rem ============================================
rem  Auto-start wrapper for VideoCreat backend
rem  Skips if port 8081 is already listening
rem  (prevents duplicates when started manually)
rem  Invoked by autostart_server.vbs (hidden)
rem ============================================
netstat -ano | findstr /c:":8081" | findstr /c:"LISTENING" >nul 2>&1
if not errorlevel 1 exit /b 0
call "%~dp0start_server.cmd"
