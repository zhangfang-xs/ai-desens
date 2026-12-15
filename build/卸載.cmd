@echo off
rem AI Desens uninstaller (asks before deleting the code table)
"%~dp0python\python.exe" -m desens uninstall --ask
echo.
pause
