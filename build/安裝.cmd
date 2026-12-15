@echo off
rem AI Desens installer (current user only, no admin rights needed)
"%~dp0python\python.exe" -m desens install
echo.
pause
