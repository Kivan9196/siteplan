# 설치와 인증키 발급

[처음으로](../README.md) · [첫 작업 따라 하기](USAGE.md) · [오류 해결](TROUBLESHOOTING.md)

**준비물**　Windows 10·11 x64, 인터넷, 로컬 여유 공간 1 GB와 각자 발급받은 브이월드 키가 필요합니다. 도곽 시험은 인증키 없이 진행할 수 있습니다. DXF·3DM 저장에는 CAD·Rhino·SketchUp 설치가 필요하지 않습니다.

앱 설치와 기본 실행은 현재 Windows 사용자의 권한으로 진행합니다. 전용 Python은 사용자 폴더에 설치합니다. 별도 CAD나 변환기 설치에는 해당 제품의 권한과 라이선스가 필요할 수 있습니다. 관리형 PC에서는 조직의 정책을 우선합니다. **DWG 그림 내장**은 별도 선택 기능이며 PowerShell 스크립트가 허용될 때만 사용할 수 있습니다. 실행 정책을 낮추거나 보안 프로그램을 끄지 마세요.

## 1. 소스 ZIP으로 시작하기

1. Windows **설정 → 시스템 → 정보**에서 64비트 운영 체제와 x64 기반 프로세서를 확인합니다.
2. 확인한 저장소에서 **Code → Download ZIP**을 누릅니다. 정해진 버전을 원하면 **Tags**에서 해당 버전의 ZIP을 고릅니다. [GitHub 다운로드 안내](https://docs.github.com/en/repositories/working-with-files/using-files/downloading-source-code-archives)
3. 파일을 우클릭해 **모두 추출**을 선택하세요. 압축을 푼 폴더 안에서 `start.bat`을 실행합니다. Windows의 기본 curl.exe, tar.exe와 Windows PowerShell을 사용합니다.
4. 설치 안내를 읽고 **Y**를 누르면 전용 Python과 패키지 32개를 내려받습니다. **N**을 누르면 설치를 취소합니다. 설치 뒤에도 앱을 사용하는 동안 명령 창을 닫지 마세요.
5. **데이터 설정 → 사용 현황 → 이용 안내 · 라이선스**에서 접속 대상, 설정 삭제와 이용 범위를 확인하세요. 설정 창이 보이지 않으면 메인 화면 하단의 **데이터 설정**을 클릭하세요.

![소스 버전의 설치 여부 선택](images/source-start.png)

![첫 설정 화면의 이용 안내와 라이선스 버튼](images/notice.png)

<a id="check"></a>
### 출처와 설치 파일 확인

게시자가 공유한 저장소 소유자와 URL, 배포 태그가 일치하는지 먼저 확인하세요. 공개 소스에는 앱 실행 바이너리를 넣지 않습니다. 해시와 실제 다운로드 주소는 `dependencies.json`에 있습니다. `setup.bat`은 고정된 Python 배포본의 해시를 대조하고, 설치 스크립트는 각 휠의 해시와 패키지 버전을 검사합니다. 이 검사는 저장소 자체의 신원을 인증하지 않습니다.

출처가 불명확하거나 해시가 일치하지 않으면 중단하세요. 설치나 실행이 차단되면 관리자에게 문의하세요. GitHub와 PyPI 및 파일 전송 서버 접속이 필요합니다. 공급처가 원본을 바꾸거나 사용 중지한 경우 임의로 검사값을 바꾸지 마세요.

## 2. 브이월드 키 등록

1. [브이월드 오픈API](https://www.vworld.kr/v4po_openapi_s001.do)에서 본인 계정으로 로그인합니다. **인증키 발급 → 발급 바로가기**를 선택합니다. 이미 키가 있다면 계정에서 키 상태와 서비스 URL을 확인합니다.
2. 발급 화면에서 사용할 서비스의 목적과 URL 등 실제 정보를 입력합니다. 주소 검색, 필지·건물 등 공간정보 조회에 필요한 API를 사용할 수 있는지 확인합니다. 선택 항목이나 승인 절차는 사이트 안내를 따릅니다.
3. 앱에서 **데이터 설정 → API · 로그인**을 엽니다. **API 인증키**에는 키 값만, **서비스 URL**에는 발급 시 등록한 주소를 입력합니다. `http://localhost`는 앱의 초기값입니다. 발급 정보가 다르면 해당 주소로 바꾸세요.
4. **연결 확인**을 누릅니다. 성공하면 **저장하고 닫기**를 누르세요. 다음에 열었을 때 인증키 입력칸이 비어 있어도 **저장된 키가 있습니다**라고 표시되면 다시 입력할 필요가 없습니다.

![브이월드 인증키와 서비스 URL, 국토정보플랫폼 로그인 위치](images/api.png)

연결 확인은 정해진 범위의 2D 데이터 요청 한 건을 시험합니다. 다른 레이어, 잔여 사용량, 3D 자료의 가공·저장 권한은 따로 확인해야 합니다. 비밀번호나 인증키를 GitHub에 올리지 마세요.

## 3. 필요한 프로그램만 설치

### DWG 파일이 필요할 때

1. [ODA File Converter 공식 다운로드](https://www.opendesign.com/guestfiles/oda_file_converter)에서 **Windows x64**용 설치 파일을 받습니다.
2. 설치 관리자를 실행해 안내대로 설치합니다. 설치 위치를 바꿨다면 해당 폴더를 기억해 두세요.
3. 앱의 **데이터 설정 → 출력 버전 → 다시 검색**을 누릅니다. **DWG 변환기**에 ODA가 표시되어야 합니다. 목록에 없다면 **직접 찾기**에서 `ODAFileConverter.exe`를 지정합니다.
4. **03 도면 만들기**를 실행한 뒤 **결과 폴더**에 DXF와 DWG가 모두 있는지 확인합니다. 도곽 시험 버튼은 DXF만 만듭니다.

### CAD에서 경계를 편집할 때

사용 중인 CAD가 DXF를 열고 저장할 수 있다면 먼저 그 제품으로 시험하세요. 아래 제품을 모두 설치할 필요는 없습니다.

| 프로그램 | 공식 설치 안내 | 직접 찾을 실행 파일 |
|---|---|---|
| AutoCAD · AutoCAD LT | [Autodesk 계정에서 제품 받기](https://www.autodesk.com/kr/support/download-install/individuals/download/where-to-download-software-and-updates) | `acad.exe` · `acadlt.exe` |
| GstarCAD | [GstarCAD 다운로드](https://www.gstarcad.net/download/) | `gcad.exe` |
| ZWCAD | [ZWSOFT 다운로드](https://www.zwsoft.com/download) | `ZWCAD.exe` |
| BricsCAD | [BricsCAD 설치 안내](https://help.bricsys.com/en-us/document/bricscad/installation-and-licensing/installing-bricscad/downloading-bricscad) | `bricscad.exe` |

제조사 사이트에서 보유한 라이선스에 맞는 Windows 설치 파일을 받고 설치합니다. CAD를 한 번 직접 실행해 인증과 초기 설정을 마친 뒤 시험 DXF를 열어 보세요. 앱에서 **출력 버전 → CAD**를 확인합니다. GstarCAD 그림 내장 기능은 자동화 등록이 필요합니다.

### SKP 파일이 필요할 때

1. [SketchUp 다운로드](https://www.sketchup.com/en/download/all)에서 PC에 맞는 Windows 데스크톱용 버전을 선택합니다. 웹용 SketchUp은 SKP 생성에 사용할 수 없습니다.
2. [공식 설치 절차](https://help.sketchup.com/ko-kr/installing-sketchup)에 따라 설치합니다. 직접 실행해 로그인과 최초 시작 설정을 마치고 기본 Simple 템플릿으로 빈 모델이 열리는지 확인합니다.
3. 앱에서 **출력 버전 → SketchUp**을 확인합니다. 자동 검색에 없으면 설치 폴더의 `SketchUp.exe`를 지정합니다. **04 대지 모델링 → 출력 형식**에서 **SKP만** 또는 **SKP + 3DM**을 선택합니다.

### 3DM 파일을 열고 계획고를 편집할 때

1. [Rhino 공식 다운로드](https://www.rhino3d.com/kr/download/)에서 **Rhino 8**의 Windows 설치 파일을 받습니다. 기존 Rhino 6·7 설치본도 앱에서 선택할 수 있습니다.
2. 설치를 마치고 Rhino를 직접 실행하여 라이선스 설정을 완료합니다. 새 모델을 열어 정상 실행을 확인합니다.
3. 앱의 **출력 버전 → Rhino**에서 설치본을 확인합니다. 필요하면 설치 폴더의 `System\Rhino.exe`를 지정합니다. 앱에서 생성한 모델을 선택하고 **04 대지 모델링 → Rhino 계획고·보정**으로 엽니다.

3DM 파일 자체는 Rhino와 SketchUp을 설치하지 않아도 저장할 수 있습니다. 수신자가 Rhino 7을 쓰면 **Rhino · 3DM → 3DM 7**로 저장하세요.

### 수치지형도와 정사영상이 필요할 때

1. [Microsoft Edge](https://explore.microsoft.com/en-us/edge/download) 또는 [Google Chrome](https://www.google.com/intl/ko/chrome/) 중 하나를 설치합니다. 이미 있다면 그대로 사용합니다.
2. **데이터 설정 → API · 로그인 → 로그인 창 열기**를 누르고 전용 브라우저에서 [국토정보플랫폼](https://map.ngii.go.kr/mn/mainPage.do)에 직접 로그인합니다.
3. 작업본 선택 후 **01 작업본 만들기 → 수치지형도 받기** 또는 **04 대지 모델링 → 정사영상과 항공사진 → 국토원 신청**을 사용합니다. 저장한 입력값 자동 입력은 선택 사항입니다. 사이트의 동의·제출은 직접 합니다. [개인정보 처리와 신청 동의](DATA.md)를 먼저 확인하세요.

## 4. 자동 인식 결과 확인

**데이터 설정 → 출력 버전**을 엽니다. 위쪽은 프로그램 설치본이고 아래쪽은 저장할 파일의 규격입니다. 변경 후 **예상 출력**을 확인하고 **저장하고 닫기**를 누르세요.

![프로그램 선택과 저장 형식이 분리된 출력 버전 화면](images/versions.png)

| 대상 | 자동 선택과 한계 |
|---|---|
| SketchUp | 기본 템플릿을 찾은 Windows용 2021 이상 중 최신 버전으로 저장합니다. 2021·2022는 실시간 항공영상에 제한이 있습니다. |
| Rhino | 6·7·8 중 최신 지원 설치본에 맞춥니다. 없으면 기본 8 형식으로 저장하고 자동 열기를 생략합니다. |
| CAD | 지원하는 도면 규격이 높은 제품을 우선하고 제품 연도를 비교합니다. 수동 규격은 2010·2013·2018입니다. 미감지 시 기본 규격은 2013입니다. |
| ODA | DWG 변환에 사용합니다. 없으면 DXF를 사용하세요. |

**직접 찾기**는 해당 제품의 설치된 실행 파일을 선택할 때 씁니다. 설치 관리자나 바탕화면 바로가기는 선택하지 마세요. 설치를 바꿨다면 **다시 검색**을, 지정한 경로를 해제하려면 **모두 자동으로**를 누르세요.

앱의 검색 대상은 AutoCAD·LT 2010 이상, GstarCAD·ZWCAD 2018 이상과 BricsCAD V18 이상입니다. 제품 연도와 파일 규격은 다를 수 있습니다. 예를 들어 GstarCAD 2020에서는 2018 규격을 사용합니다. ZWCAD 2018과 BricsCAD V18은 보수적으로 2013을 선택합니다. 실제 시험 범위는 [검증 기록](DEVELOPMENT.md#tested)에 있습니다.

## 5. 설치 확인

- **환경 점검 → 진행 기록**에서 프로그램 인식 결과를 확인합니다.
- **데이터 설정 → 도곽 · 로고 → 샘플 도곽 저장**을 누릅니다. `미리보기` 폴더에서 새 DXF를 확인하세요. [샘플 편집 방법](DATA.md#sample)
- [사용 설명서](USAGE.md)에서 작은 범위의 첫 작업을 따라 하세요. 조회가 실패하면 [증상별 해결 방법](TROUBLESHOOTING.md)을 확인합니다.
