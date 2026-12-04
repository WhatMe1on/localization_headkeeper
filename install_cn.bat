@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ========================================================
echo   HeadKeeper Playtest 简体中文汉化补丁 - 一键安装
echo ========================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 未检测到 Python，请先安装 Python 3.10 或更高版本：
    echo        https://www.python.org/downloads/
    echo        （安装时请勾选 "Add Python to PATH"）
    echo.
    pause
    exit /b 1
)

if not "%~1"=="" (
    echo 检测到拖放路径：%~1
    python scripts\build_all.py install --game-pck "%~1"
) else (
    python scripts\build_all.py install
)

if errorlevel 1 (
    echo.
    echo [提示] 如果未自动找到游戏目录，请直接将 Steam 游戏文件夹中的
    echo        head_keeper.pck 拖放到本脚本 (install_cn.bat) 图标上重试。
    echo.
    pause
    exit /b 1
)

echo.
echo [完成] 汉化补丁安装成功！现在可以直接通过 Steam 启动游戏。
echo        游戏内默认即显示简体中文，游玩时按住 Alt 可临时查看英文原文。
echo.
pause
