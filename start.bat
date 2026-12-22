@echo off
setlocal
cd /d "%~dp0"
where node >nul 2>&1 || (echo Node.js 18+ is required.& exit /b 1)
where npm >nul 2>&1 || (echo npm is required.& exit /b 1)
set "PYTHON="
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYTHON="%LOCALAPPDATA%\Programs\Python\Python312\python.exe""
if not defined PYTHON for /f "delims=" %%P in ('where python 2^>nul') do if not defined PYTHON set "PYTHON="%%P""
if not defined PYTHON (echo Python 3.10+ is required. Install it from python.org and restart this script.& exit /b 1)
if not exist backend\.venv\Scripts\python.exe %PYTHON% -m venv backend\.venv
if not exist backend\.venv\Scripts\python.exe (echo Python virtual environment setup failed.& exit /b 1)
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt || exit /b 1
pushd frontend
if not exist node_modules call npm install || (popd& exit /b 1)
popd
backend\.venv\Scripts\python.exe -c "from backend.app.storage.service import StorageService; StorageService('data')" || (echo JSON storage initialization failed.& exit /b 1)
start "PriorityFlow API" /D "%~dp0backend" "%~dp0backend\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
timeout /t 2 /nobreak >nul
start "PriorityFlow UI" cmd /k "cd /d ""%~dp0frontend"" && npm run dev"
echo PriorityFlow is starting at http://localhost:5173
start http://localhost:5173
endlocal
