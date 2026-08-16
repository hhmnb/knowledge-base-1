@echo off
chcp 65001 >nul
cd /d "%~dp0"
cls

:menu
echo ╔══════════════════════════════════╗
echo ║       知识库工具包               ║
echo ╠══════════════════════════════════╣
echo ║  1. 更新中度关联链接             ║
echo ║  2. 查看输出状态                 ║
echo ║  3. 推荐选题（查重）             ║
echo ║  4. 记录本次输出                 ║
echo ║  5. 退出                         ║
echo ╚══════════════════════════════════╝
echo.
set /p choice="请选择 (1-5): "

if "%choice%"=="1" goto relate
if "%choice%"=="2" goto status
if "%choice%"=="3" goto recommend
if "%choice%"=="4" goto record
if "%choice%"=="5" goto end
goto menu

:relate
echo.
echo 🔗 正在更新中度关联链接...
"C:\Program Files\Python312\python.exe" _inbox\scripts\relate_medium.py --vault . --notes-dir _inbox
echo.
echo ✅ 完成！
pause
goto menu

:status
echo.
"C:\Program Files\Python312\python.exe" _inbox\scripts\check_dedup.py --status
echo.
pause
goto menu

:recommend
echo.
"C:\Program Files\Python312\python.exe" _inbox\scripts\check_dedup.py --recommend
echo.
pause
goto menu

:record
echo.
set /p title="输入内容标题: "
set /p fmt="输入形式 (口播文案/文章/金句卡): "
set /p angle="输入切入角度: "
set /p concept="输入核心概念: "
echo.
"C:\Program Files\Python312\python.exe" _inbox\scripts\record_output.py --title "%title%" --format "%fmt%" --angle "%angle%" --concept "%concept%"
echo.
pause
goto menu

:end
echo 再见！
timeout /t 1 >nul
