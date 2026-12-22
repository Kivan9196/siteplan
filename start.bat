@echo off
chcp 65001 >nul
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONUTF8=1"
set "VWORLD_API_KEY="
set "VWORLD_DOMAIN="
set "JIJEOK_HOME="
set "JIJEOK_WORK="
if not defined LOCALAPPDATA goto failed
set "BASE=%LOCALAPPDATA%\지적도 및 대지 생성"
set "DEST=%BASE%\source-119rc10"
set "PY=%DEST%\python.exe"
title 지적도 및 대지 생성
if not exist "%PY%" goto install
if not exist "%DEST%\.ready" goto install
"%PY%" -I -B -X utf8 tools\install_source.py check
if not errorlevel 1 goto run
echo   실행 환경 누락 또는 변경이 감지되었습니다.
:install
call setup.bat
if errorlevel 1 goto stopped
:run
"%PY%" -E -s -B -X utf8 -m jijeokdo gui || goto failed
popd
exit /b 0
:stopped
popd
exit /b 1
:failed
echo   실행 실패. 위의 오류를 확인하세요. 실행 환경 복구에는 setup.bat을 사용합니다.
if not defined SITEPLAN_UNATTENDED pause
popd
exit /b 1
