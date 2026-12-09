@echo off
rem TRADER - pornire locala (dublu-clic). Prima data pregateste aplicatia, apoi deschide fereastra ei.
setlocal
pushd "%~dp0" || exit /b 1

rem --- 1. mediul Python (.venv) ---
if not exist ".venv\Scripts\python.exe" goto :make_venv

rem The venv exists: is it still usable? (the Python it was made from may have been removed or upgraded)
".venv\Scripts\python.exe" -m pip --version >nul 2>nul
if errorlevel 1 goto :broken_venv
".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
if errorlevel 1 goto :broken_venv
goto :have_venv

:broken_venv
echo.
echo  Mediul Python al aplicatiei nu mai merge. Il refac, dureaza cateva minute.
echo.
rmdir /s /q ".venv"
rem a running pythonw.exe keeps part of the folder alive, so test the folder, not one file in it
if exist ".venv" goto :locked

:make_venv
where py >nul 2>nul
if errorlevel 1 goto :no_python
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
if errorlevel 1 goto :no_python

echo.
echo  TRADER - prima pornire
echo  Pregatesc aplicatia. Dureaza cateva minute, o singura data.
echo  Nu inchide aceasta fereastra.
echo.
py -3 -m venv .venv
if errorlevel 1 goto :failed

rem --- 2. componentele (pip install) ---
:have_venv
rem engine\pyproject.toml is copied into the venv after every good install; a different copy means new dependencies.
fc /b "engine\pyproject.toml" ".venv\pyproject.stamp" >nul 2>nul
if errorlevel 1 goto :install
".venv\Scripts\python.exe" -c "import trader.serve" >nul 2>nul
if errorlevel 1 goto :install
goto :run

:install
echo.
echo  Instalez componentele necesare. Dureaza cateva minute, nu inchide fereastra.
echo.
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -e engine
if errorlevel 1 goto :install_failed
copy /y "engine\pyproject.toml" ".venv\pyproject.stamp" >nul
goto :run

:install_failed
rem No internet, say: if the program still starts, start it (the stamp stays unwritten, so the next launch tries again).
".venv\Scripts\python.exe" -c "import trader.serve" >nul 2>nul
if errorlevel 1 goto :failed
echo.
echo  Nu am putut actualiza componentele (lipseste internetul?). Pornesc cu ce este deja instalat.
echo.
ping -n 4 127.0.0.1 >nul

rem --- 3. pornirea (fara fereastra de consola) ---
:run
start "" ".venv\Scripts\pythonw.exe" -m trader.serve --open --radar
popd
exit /b 0

:no_python
echo.
echo  Nu am gasit Python 3.11 sau mai nou pe acest calculator.
echo  Instaleaza-l de la https://www.python.org/downloads/ (varianta pentru Windows),
echo  apoi da din nou dublu-clic pe start-local.bat.
echo.
pause
popd
exit /b 1

:locked
echo.
echo  Nu pot sterge mediul vechi, pentru ca TRADER inca ruleaza din el.
echo  Da dublu-clic pe stop-local.bat, apoi din nou pe start-local.bat.
echo.
pause
popd
exit /b 1

:failed
echo.
echo  Pregatirea aplicatiei nu a reusit. Verifica ca Python 3.11 sau mai nou este instalat
echo  si ca ai conexiune la internet, apoi da din nou dublu-clic pe start-local.bat.
echo  Daca problema ramane, fotografiaza mesajele de mai sus si trimite-le.
echo.
pause
popd
exit /b 1
