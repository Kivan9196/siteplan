# 외부 구성요소 및 재배포 안내

지적도 및 대지 생성 1.19.0-rc10  ·  2026-12-22

## 이 배포본에 담긴 것

직접 작성한 프로그램에는 LICENSE의 MIT 조건을 적용합니다. 상업적 사용·수정·재배포가 가능하며 복제물 또는 상당 부분에 저작권 표시와 허가문을 유지하세요. 외부 서비스, 상표, 데이터, 지도·영상, 사용자가 추가한 도곽·글꼴·모델에는 이 허가가 적용되지 않습니다.

이 저장소에는 소스, 문서와 검증 목록을 담습니다. Python·패키지·네이티브 라이브러리·타사 글꼴·CAD 프로그램과 그 설치 파일은 동봉하지 않습니다. curl.exe, tar.exe, Windows PowerShell은 Windows 설치본을 사용합니다. Windows 글꼴은 설치된 시스템에서 사용합니다. PDF·도면에 포함되는 글꼴의 임베딩 및 배포 조건을 확인하세요.

## 첫 설치에서 직접 받는 파일

버전, 내려받는 주소, 크기, SHA-256은 dependencies.json에 고정했습니다. Python은 Astral의 python-build-standalone Windows x64 빌드입니다. 설치 원본은 각 배포자와 파일 서버에서 사용자 PC로 직접 전달됩니다. 별도의 CPU용 빌드나 최신 버전으로 자동 대체하지 않습니다.

아래 표시는 주 패키지의 식별자입니다. 세부 예외와 함께 들어 있는 구성요소는 원본 고지문을 우선하세요. 설치 뒤 개인 폴더의 source-119rc10 아래 현재 실행 환경에서 Python의 LICENSE.txt, Tcl/Tk의 license.terms, Lib/site-packages의 각 dist-info, 패키지 폴더의 LICENSE·COPYING·NOTICE·METADATA를 확인할 수 있습니다. 휠은 pip에서 해시 확인 후 설치하며 별도의 휠 캐시를 사용하지 않습니다.

- CPython  3.12.16  ·  PSF-2.0 + bundled components
  https://github.com/astral-sh/python-build-standalone/releases/tag/20261215
- affine  3.0.1  ·  BSD-3-Clause
  https://pypi.org/project/affine/3.0.1/
- aiohappyeyeballs  2.7.1  ·  PSF-2.0
  https://pypi.org/project/aiohappyeyeballs/2.7.1/
- aiohttp  3.14.5  ·  Apache-2.0 AND MIT
  https://pypi.org/project/aiohttp/3.14.5/
- aiosignal  1.4.0  ·  Apache-2.0
  https://pypi.org/project/aiosignal/1.4.0/
- attrs  26.1.0  ·  MIT
  https://pypi.org/project/attrs/26.1.0/
- certifi  2026.11.20  ·  MPL-2.0
  https://pypi.org/project/certifi/2026.11.20/
- charset-normalizer  3.5.3  ·  MIT
  https://pypi.org/project/charset-normalizer/3.5.3/
- click  8.5.1  ·  BSD-3-Clause
  https://pypi.org/project/click/8.5.1/
- DracoPy  2.2.0  ·  Apache-2.0
  https://pypi.org/project/DracoPy/2.2.0/
- ezdxf  1.4.5  ·  MIT
  https://pypi.org/project/ezdxf/1.4.5/
- fonttools  4.69.1  ·  MIT
  https://pypi.org/project/fonttools/4.69.1/
- frozenlist  1.8.0  ·  Apache-2.0
  https://pypi.org/project/frozenlist/1.8.0/
- fsspec  2026.7.0  ·  BSD-3-Clause
  https://pypi.org/project/fsspec/2026.7.0/
- idna  3.22  ·  BSD-3-Clause
  https://pypi.org/project/idna/3.22/
- multidict  6.9.1  ·  Apache-2.0
  https://pypi.org/project/multidict/6.9.1/
- numpy  2.5.2  ·  BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0
  https://pypi.org/project/numpy/2.5.2/
- pillow  13.0.0  ·  MIT-CMU
  https://pypi.org/project/pillow/13.0.0/
- propcache  0.5.4  ·  Apache-2.0
  https://pypi.org/project/propcache/0.5.4/
- pyparsing  3.3.4  ·  MIT
  https://pypi.org/project/pyparsing/3.3.4/
- pyproj  3.8.0  ·  MIT
  https://pypi.org/project/pyproj/3.8.0/
- pyshp  3.1.6  ·  MIT
  https://pypi.org/project/pyshp/3.1.6/
- PyYAML  6.0.3  ·  MIT
  https://pypi.org/project/PyYAML/6.0.3/
- rasterio  1.5.2  ·  BSD-3-Clause
  https://pypi.org/project/rasterio/1.5.2/
- reportlab  5.1.3  ·  BSD (ReportLab)
  https://pypi.org/project/reportlab/5.1.3/
- requests  2.34.2  ·  Apache-2.0
  https://pypi.org/project/requests/2.34.2/
- rhino3dm  9.2.0  ·  MIT
  https://pypi.org/project/rhino3dm/9.2.0/
- scipy  1.18.0  ·  BSD-3-Clause
  https://pypi.org/project/scipy/1.18.0/
- shapely  2.2.0  ·  BSD-3-Clause
  https://pypi.org/project/shapely/2.2.0/
- typing_extensions  4.16.0  ·  PSF-2.0
  https://pypi.org/project/typing_extensions/4.16.0/
- urllib3  2.8.1  ·  MIT
  https://pypi.org/project/urllib3/2.8.1/
- websocket-client  1.9.0  ·  Apache-2.0
  https://pypi.org/project/websocket-client/1.9.0/
- yarl  1.25.1  ·  Apache-2.0
  https://pypi.org/project/yarl/1.25.1/

## 설치 폴더를 묶어 다시 배포하려는 경우

위 목록만으로 설치본 재배포 조건이 충족되지 않습니다. 다운로드 캐시와 설치 폴더는 배포 ZIP에서 제외하세요. 다음 사항을 검토하기 전에는 오프라인 재패키지를 권장하지 않습니다.

- MIT·BSD·ISC·PSF 계열은 저작권, 조건과 면책 고지를 보존합니다. Apache-2.0은 라이선스와 해당 NOTICE, 수정 표시 등 조건을 따릅니다. 패키지별 다른 조건도 확인하세요.
- Shapely에는 GEOS가 포함됩니다. GEOS의 LGPL 버전과 링크 방식에 따른 라이선스 사본, 대응 소스 제공 방식 및 수정된 라이브러리로 교체할 수 있는 조건을 검토하세요. https://libgeos.org/usage/faq/
- certifi의 MPL-2.0 적용 파일은 실행물 배포 시 해당 소스와 취득 방법을 안내해야 하는지 검토합니다. https://www.mozilla.org/en-US/MPL/2.0/FAQ/
- Rasterio의 GDAL과 관련 DLL, PROJ·좌표 자료, NumPy·SciPy의 OpenBLAS와 컴파일러 런타임, Pillow의 영상 코덱, DracoPy·rhino3dm 내부 구성요소는 각각 별도 검토 대상입니다. Windows VC 런타임 재배포 권한을 패키지의 대표 라이선스로 판단하지 마세요.
- ReportLab의 fonts 폴더에는 Bitstream Vera와 Dark Garden 등 별도 조건이 적용되는 글꼴이 있습니다. 글꼴 파일의 재배포, 수정, 폰트명, 문서 내 포함은 각각 확인해야 합니다.
- Python 배포본에는 Tcl/Tk, OpenSSL, pip와 딸린 구성요소가 있습니다. 각각의 저작권과 사용 조건을 유지하세요. https://docs.python.org/3/license.html
- ODA File Converter, SketchUp, Rhino, CAD, 브라우저는 각 공식 배포처에서 별도 설치하세요. 업무용 사용과 자동화 허용 범위도 각 라이선스에 따릅니다.

## 외부 공간정보

프로그램을 공개해도 사용한 지도·도면·영상의 배포 허가가 따라오지 않습니다. 각 기관의 자료별 조건, 출처 및 변경 표시, 개인정보와 보안 제한을 확인하세요. PRIVACY.md와 출력 폴더의 자료_출처와_이용안내.txt를 함께 확인하세요.

- ESA WorldCover 2021 v200  ·  CC BY 4.0  https://creativecommons.org/licenses/by/4.0/
  © ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium
  https://doi.org/10.5281/zenodo.7254221  ·  물 영역 벡터화·병합·좌표 변환 시 해당
- Copernicus DEM GLO-30  ·  https://registry.opendata.aws/copernicus-dem/
  produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.
