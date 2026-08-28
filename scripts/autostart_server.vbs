' Hidden launcher for VideoCreat backend (runs at Windows startup)
Set sh = CreateObject("WScript.Shell")
sh.Run "cmd /c ""C:\VideoCreat\scripts\autostart_server.cmd""", 0, False
