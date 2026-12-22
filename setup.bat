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
title 지적도 및 대지 생성 - 실행 환경 준비
echo.
echo   지적도 및 대지 생성    /    실행 환경 준비
echo.
echo   이 PC의 개인 폴더에 전용 Python과 라이브러리를 설치합니다.
echo   GitHub의 Astral 배포본과 PyPI에서 33개 파일을 직접 받습니다.
echo   약 156 MiB, 설치 공간 1 GB 이상을 권장합니다.
echo   접속 IP와 요청 기록은 각 제공처와 CDN에서 처리될 수 있습니다.
echo   PRIVACY.md와 THIRD_PARTY_NOTICES.md를 먼저 확인하세요.
echo   주소나 인증키는 설치에 쓰지 않습니다.
if exist "%DEST%\" echo   기존 실행 환경은 별도로 보관합니다. 작업 중인 앱을 먼저 닫으세요.
echo.
"%SystemRoot%\System32\choice.exe" /C YN /N /M "  설치 또는 복구를 진행할까요?  Y = 예   N = 아니요   "
if errorlevel 2 goto cancelled
if not errorlevel 1 goto cancelled
if not exist "%BASE%\" mkdir "%BASE%" || goto failed
set "TEMP_DIR=%BASE%\new-%RANDOM%-%RANDOM%"
mkdir "%TEMP_DIR%" || goto failed
set "ARCH=%TEMP_DIR%\runtime.tar.gz"
echo.
echo   [1/3] Python 내려받기 및 SHA-256 확인
"%SystemRoot%\System32\curl.exe" -q --fail --location --proto "=https" --proto-redir "=https" --connect-timeout 20 --max-time 600 --silent --show-error --output "%ARCH%" "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.12.16%%2B20261215-x86_64-pc-windows-msvc-install_only.tar.gz" || goto failed
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "if ((Get-FileHash -LiteralPath $env:ARCH -Algorithm SHA256).Hash -ne 'b5bd28026facbca690b9bd546d98e638a1fa9351298de0896f0d31073c4e7a81') { exit 1 }" || goto failed
"%SystemRoot%\System32\tar.exe" -xzf "%ARCH%" -C "%TEMP_DIR%" --strip-components 1 || goto failed
if exist "%DEST%\" ren "%DEST%" "previous-%RANDOM%-%RANDOM%" || goto failed
ren "%TEMP_DIR%" "source-119rc10" || goto failed
echo   [2/3] 라이브러리 32개 설치 및 검사
"%PY%" -I -B -X utf8 tools\install_source.py install || goto failed
echo   [3/3] 설치 완료. 다음부터는 start.bat을 실행하세요.
popd
exit /b 0
:cancelled
echo   다운로드하지 않고 종료합니다.
popd
exit /b 2
:failed
echo   설치 중단. 위 메시지와 네트워크, 저장 공간, 파일 출처를 확인하세요.
echo   보안 정책 차단이나 해시 오류가 발생하면 실행을 중단하세요.
if not defined SITEPLAN_UNATTENDED pause
popd
exit /b 1
