@echo off
rem ============================================
rem  VideoCreat - English Story Video Studio
rem  Start backend server on port 8081
rem  令牌与 API 密钥均在 scripts\secret.cmd（不入库）
rem ============================================
cd /d "%~dp0.."
setlocal
set PORT=8081
if exist "%~dp0secret.cmd" call "%~dp0secret.cmd"
set TOKEN=%WEB_TOKEN%
echo Starting VideoCreat server: http://localhost:%PORT%
python server.py --port %PORT% --token %TOKEN%
