@echo off
REM NapCat launcher with UTF-8 console so Chinese logs render correctly.
chcp 65001 >nul
cd /d "C:\CSstuff\NapCat.Shell.Windows.OneKey\NapCat.44498.Shell"
title NapCat-Ivy (UTF-8)
NapCatWinBootMain.exe 1461304492
