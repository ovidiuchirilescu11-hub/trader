@echo off
rem TRADER - oprire (dublu-clic). Opreste serverul local daca ruleaza; un nou dublu-clic pe start-local.bat il porneste iar.
setlocal
pushd "%~dp0" || exit /b 1

if not exist ".venv\Scripts\python.exe" goto :not_running
".venv\Scripts\python.exe" -m trader.serve --stop
goto :done

:not_running
echo TRADER nu ruleaza.

:done
popd
rem a moment to read the message before the window closes
ping -n 3 127.0.0.1 >nul
exit /b 0
