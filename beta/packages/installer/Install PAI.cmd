@echo off
rem Double-click to install PAI for this Windows user. No admin rights.
title PAI
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" -Guided
echo.
pause
