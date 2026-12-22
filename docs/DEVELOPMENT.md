# 개발자 안내

[사용자용 설치 안내](INSTALL.md) · [처음으로](../README.md)

이 문서는 공개용 소스를 실행·수정하는 개발자를 위한 안내입니다. 첫 실행 때 전용 Python을 내려받습니다.

## 소스에서 실행

일반 사용자는 압축을 푼 폴더의 `start.bat`을 실행하세요. `setup.bat`은 확인 후 Python 3.12.16 x64의 고정 배포본을 내려받고 SHA-256을 대조합니다. `tools/install_source.py`는 이 전용 환경에 고정된 휠만 설치합니다. 패키지 인덱스에서 임의 버전이나 하위 의존성을 가져오지 않습니다. [pip 해시 검증](https://pip.pypa.io/en/stable/topics/secure-installs/)

자동 설치에 쓰는 목록은 `dependencies.json`입니다. `requirements.txt`는 주요 의존성 참고용입니다. 버전 갱신 시 두 목록, Python 다운로드 경로와 해시, 개인 폴더의 실행 환경 이름, 고지문과 회귀 시험을 함께 갱신하세요.

## 코드 위치

| 위치 | 역할 |
|---|---|
| `jijeokdo/app.py` · `workspace_ui.py` | 메인 창과 작업 흐름 |
| `jijeokdo/settings_ui.py` · `preferences.py` | 데이터 설정, 현재 Windows 계정의 사용자 프로필 |
| `jijeokdo/installed.py` · `outputs.py` · `*_versions.py` | 프로그램 탐색과 저장 형식 선택 |
| `jijeokdo/parcel_ui.py` · `parcel_run.py` | 지도에서 필지 선택, 작업본 작성과 재검사 |
| `jijeokdo/draw.py` · `templates.py` | DXF 작성, 도곽, ODA 변환 |
| `jijeokdo/site3d/` | 지형과 시설물, SKP·3DM 생성, 계획고 및 진단 |
| `config/` · `tests/` · `tools/` | 기본 설정, 자동 시험, 실행 파일 빌드 |

## 시험하기

설치 후 저장소 루트에서 명령 프롬프트를 열고 실행합니다. 자동 시험은 임시 프로필을 사용합니다.

```bat
set "ENV_DIR=%LOCALAPPDATA%\지적도 및 대지 생성\source-119rc10"
"%ENV_DIR%\python.exe" -B -X utf8 tools\check.py -v
"%ENV_DIR%\python.exe" -B -X utf8 -m jijeokdo --help
```

개발용 CLI는 명령에 따라 네트워크에 접속할 수 있습니다. 조회 및 저장 권한을 먼저 확인하세요. 영상과 3D 저장은 별도 이용 근거를 확보했을 때만 명령 이름 앞에 `--confirm-data-rights`를 사용합니다.

## 배포 범위

일반 사용자에게 소스만 제공합니다. `tools/package_windows.py`, `Desktop.cs`, `sign.ps1`는 선택적인 별도 Windows 빌드용 개발 도구입니다. 기본 설치와 실행 과정에서 사용하지 않습니다. 외부에 별도 EXE를 제공할 경우 고지문과 라이선스, 서명, 구성요소, 설치 절차를 다시 점검해야 합니다. [공개 점검표](RELEASE.md)

<a id="tested"></a>

## 종전 출력 기능 검증 기록

아래 표는 이전 시험판의 기록입니다. 이번 소스 버전에서 다시 확인한 범위는 공개 점검표에 따로 기록했습니다.

| 확인한 범위 | 결과 | 남은 확인 |
|---|---|---|
| SketchUp | 2021·2026 감지. 2026에서 저장·재열기·솔리드와 면적 확인 | 2021은 초기 화면 이후 생성 미확인. 나머지 설치 연도별 실앱 시험 |
| Rhino | Rhino 8에서 3DM 6·7·8 형식의 도심 표본을 읽고 각 1,552개 객체의 유효성 확인 | Rhino 6·7 실앱 및 패널 수동 조작 |
| CAD | GstarCAD 2020 감지. ODA 27.1로 2010·2013·2018 도면을 DXF → DWG → DXF로 변환하고 검사 | 실제 CAD 편집, GstarCAD 그림 내장, 다른 제품의 실앱 |
| 개인 환경 | 키 없는 프로필에서 기본 도곽 시험 파일 저장 및 재열기 확인 | 사용자별 신규 인증·로그인·현장 자료 |

설치본이 검색되는 것, 파일 규격을 쓸 수 있는 것, 해당 제품에서 실제로 편집하는 것은 각각 별도로 확인합니다. 변경된 코드를 배포하기 전에 소스와 빌드 결과를 모두 시험하세요.

## 공개 저장소 관리

- `.gitignore`는 허용 목록 방식입니다. 새 파일을 추가했다면 공개할 파일만 개별 허용하고 실제 추적 목록을 대조합니다. 이미 추적한 파일과 이력은 별도로 확인합니다.
- 공개 범위와 [소스 라이선스](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository), 동봉 구성요소의 고지 및 재배포 조건을 게시 전에 검토합니다. 데이터 이용 조건은 각 제공처에서 확인합니다.
