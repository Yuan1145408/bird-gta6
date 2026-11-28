@echo off
chcp 65001 >nul
title GTA6 30FPS 启动器
cd /d "D:\gta6\_tools"
python start_game.py %*
pause
