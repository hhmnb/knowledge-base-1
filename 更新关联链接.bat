@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 🔗 正在更新中度关联链接...
"C:\Program Files\Python312\python.exe" _inbox\scripts\relate_medium.py --vault . --notes-dir _inbox
echo.
echo ✅ 完成！按任意键退出
pause >nul
