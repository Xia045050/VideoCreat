' Hidden launcher for VideoCreat frpc tunnel (runs at Windows startup)
Set sh = CreateObject("WScript.Shell")
sh.Run "cmd /c ""C:\VideoCreat\scripts\autostart_tunnel.cmd""", 0, False
