@echo off
title VIctory-NVIDIA optimized launch
setlocal

set "GAMEDIR=D:\gta6\GTA6\GTA6 Xbox本体\GTA6.Xbox.v1.0.2.1-CYBERLEEK"
set "SLDIR=D:\gta6\GTA6\移植启动器-11.27整合版\移植启动器-整合版\XDGAME\13-VIctory-NVIDIA-48ad785\nvidia-sdk\Streamline\bin\x64"

echo ============================================================
echo   VIctory-NVIDIA v2026.11.28.01 OPTIMIZED
echo ============================================================
echo.

set VICTORY_FILL_TITLE=1
set VICTORY_ASYNC_SUBMIT=1
set VICTORY_D3D12_BACKGROUND=1
set VICTORY_JOIN_PARTS=8
set VICTORY_JOIN_LISTS=48
set VICTORY_JOIN_COPIES=1
set VICTORY_INDIRECT_MERGE=1
set VICTORY_WIDE_MERGE=1
set VICTORY_TEXTURE_NO_WAIT=1
set VICTORY_UPLOAD_AHEAD=1
set VICTORY_SEND_CHANGED=1
set VICTORY_REFRESH_AHEAD=1
set VICTORY_WIDE_REFRESH=1
set VICTORY_LIGHT_REFRESH=1
set VICTORY_REFRESH_FRONT=1
set VICTORY_THIN=0
set VICTORY_CARD_ROOM_FOR_TARGETS_MB=1536
set VICTORY_SLOT_EVICT=1
set VICTORY_ALLOCATOR_TRIM=1
set VICTORY_BUDGET_PACK=1
set VICTORY_LEVELS_ON_DEMAND=1
set VICTORY_TEXTURE_BUDGET_MB=2048
set VICTORY_RT_TRACE=0
set VICTORY_SKIP_RT_SHADOW=1
set VICTORY_ACTIVATE_RAYS=0
set VICTORY_BVH_BUILDER=0
set "VICTORY_STREAMLINE_DIR=%SLDIR%"

echo   FILL_TITLE    = %VICTORY_FILL_TITLE%
echo   JOIN_PARTS    = %VICTORY_JOIN_PARTS%
echo   THIN          = %VICTORY_THIN%
echo   ASYNC_SUBMIT  = %VICTORY_ASYNC_SUBMIT%
echo.
echo   Mode: Series S + DLSS Quality + cap 30
echo   In game: F1 settings, F3 stats
echo.
echo ============================================================
echo   Press any key to launch
echo ============================================================
pause >nul

cd /d "%GAMEDIR%"
if errorlevel 1 (
  echo ERROR: cannot cd to %GAMEDIR%
  pause
  exit /b 1
)
victory.exe play --series-s --dlss quality --fps 30

echo.
echo Game exited
pause
