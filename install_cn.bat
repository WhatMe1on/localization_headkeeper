@echo off
rem NOTE: keep this file GBK-encoded with CRLF line endings - cmd.exe requires it.
chcp 936 >nul
setlocal EnableExtensions
cd /d "%~dp0"
rem 固定 python 输出编码：GBK 控制台 + 兜底不崩溃
set "PYTHONIOENCODING=gbk:backslashreplace"

echo ========================================================
echo   HeadKeeper Playtest 简体中文汉化补丁 - 一键安装
echo ========================================================
echo.

rem 查找可用的 Python 3.10+：优先 py 启动器，可避开微软商店占位符
set "PYEXE="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if not errorlevel 1 goto :use_py_launcher
python -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if not errorlevel 1 goto :use_python
goto :no_python

:use_py_launcher
set "PYEXE=py -3"
goto :check_target

:use_python
set "PYEXE=python"
goto :check_target

:no_python
echo [错误] 未检测到 Python 3.10 或更高版本，请先安装：
echo        https://www.python.org/downloads/
echo        安装时请勾选 Add Python to PATH 这一项。
echo.
pause
exit /b 1

rem 解析拖放参数：支持 head_keeper.pck 文件，也支持直接拖游戏文件夹
:check_target
if "%~1"=="" goto :run_auto

set "TARGET=%~f1"
if exist "%TARGET%\" set "TARGET=%TARGET%\head_keeper.pck"
if exist "%TARGET%" goto :run_target
if exist "%TARGET%.bak" goto :run_target
goto :bad_target

:run_target
echo 检测到拖放路径：%TARGET%
%PYEXE% scripts\build_all.py install --game-pck "%TARGET%"
goto :check_result

:bad_target
echo [错误] 拖放的路径无效：%TARGET%
echo        请把游戏目录里的 head_keeper.pck 或整个游戏文件夹拖到本脚本上。
echo.
pause
exit /b 1

:run_auto
%PYEXE% scripts\build_all.py install

:check_result
if errorlevel 1 goto :fail

echo.
echo [完成] 汉化补丁安装成功！现在可以直接通过 Steam 启动游戏。
echo        游戏内默认即显示简体中文，游玩时按住 Alt 可临时查看英文原文。
echo.
pause
exit /b 0

:fail
echo.
echo [提示] 安装未能完成，请先关闭游戏再试。
echo        如果未自动找到游戏目录，请把 Steam 游戏文件夹里的
echo        head_keeper.pck 拖放到 install_cn.bat 图标上重试。
echo.
pause
exit /b 1
