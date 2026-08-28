@echo off
rem ============================================
rem  SakuraFrp 公网隧道启动（把本地 8081 暴露到公网）
rem  公网地址: https://frp-boy.com:61198  （自动 HTTPS，机房强制 HTTPS）
rem  隧道 ID:  28880011 (videocreat_web, node 44 济南三线PLUS3)
rem  重启后端口不变（隧道固定），若被删需到 https://www.natfrp.com/user/穿透工具 重建
rem  注意：本文件必须保持 GBK 编码（中文环境 cmd），勿用 UTF-8 保存！
rem ============================================
setlocal
cd /d "%~dp0.."

rem 读取访问令牌（NATFRP_TOKEN 在 scripts\secret.cmd，不入库）
if exist "%~dp0secret.cmd" call "%~dp0secret.cmd"
if "%NATFRP_TOKEN%"=="" (
    rem 兼容旧项目共享令牌位置
    if exist "C:\HIstoryProjectManager\scripts\secret.cmd" call "C:\HIstoryProjectManager\scripts\secret.cmd"
)
if "%NATFRP_TOKEN%"=="" (
    echo [错误] 未找到 NATFRP_TOKEN，请检查 scripts\secret.cmd
    pause
    exit /b 1
)

echo 启动 SakuraFrp 隧道: videocreat_web -^> 127.0.0.1:8081
echo 公网地址: https://frp-boy.com:61198
echo 按 Ctrl+C 停止...
"%~dp0frpc.exe" -f %NATFRP_TOKEN%:28880011 -n
