@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ========================================================
echo   HeadKeeper Playtest 简体中文汉化补丁 - 一键还原原版
echo ========================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 未检测到 Python，请手动在游戏目录中将 head_keeper.pck.bak
    echo        改名覆盖回 head_keeper.pck，或在 Steam 中验证游戏文件完整性。
    echo.
    pause
    exit /b 1
)

if not "%~1"=="" (
    echo 检测到拖放路径：%~1
    python scripts\build_all.py restore --game-pck "%~1"
) else (
    python scripts\build_all.py restore
)

if errorlevel 1 (
    echo.
    echo [提示] 如果未自动找到游戏目录，请将游戏目录中的 head_keeper.pck
    echo        拖放到本脚本 (restore_original.bat) 图标上重试。
    echo.
    pause
    exit /b 1
)

echo.
echo [完成] 已还原为原版游戏文件。
echo.
pause
