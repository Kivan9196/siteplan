# 지적도 및 대지 생성: DWG 의 그림(IMAGE, 바깥 파일 연결)을 OLE 개체로 바꿔 DWG 안에 넣는다.
# GstarCAD 를 COM 으로 열어 그림마다 클립보드 → 붙여넣기(OLE) → 크기·위치 맞춤 → 맨 뒤로, 원래 IMAGE 는 지운다.
# 사용: powershell -STA -File embed_images.ps1 -dwg <파일> -list <json>
#   json: [{"path": 그림(이미 줄인 것), "x": 왼쪽아래 x, "y": 왼쪽아래 y, "w": 폭}]
param([string]$dwg, [string]$list)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$items = Get-Content -Raw -Encoding UTF8 $list | ConvertFrom-Json
if ([System.Diagnostics.Process]::GetProcessesByName("gcad").Length -gt 0) {
  Write-Output "GstarCAD가 실행 중입니다. 그림은 외부 연결로 유지됩니다."
  exit 5
}
$app = New-Object -ComObject Gcad.Application
$app.Visible = $false
$doc = $null
try {
  $doc = $app.Documents.Open($dwg)
  Start-Sleep 2
  $ms = $doc.ModelSpace
  $k = 0
  $fail = 0
  foreach ($it in $items) {
    $k++
    $img = [System.Drawing.Image]::FromFile($it.path)
    [System.Windows.Forms.Clipboard]::SetImage($img)
    $img.Dispose()
    $before = $ms.Count
    $doc.SendCommand("_PASTECLIP`n" + $it.x + "," + $it.y + "`n")
    for ($i = 0; $i -lt 60; $i++) { Start-Sleep -Milliseconds 500; if ($ms.Count -gt $before) { break } }
    if ($ms.Count -le $before) { Write-Output "실패 $k : 붙여넣기 안 됨"; $fail++; continue }
    $e = $ms.Item($ms.Count - 1)
    if ($e.ObjectName -ne 'AcDbOle2Frame') { Write-Output "실패 $k : $($e.ObjectName)"; $fail++; continue }
    $e.Width = [double]$it.w
    $p = [double[]]@([double]$it.x, [double]$it.y, 0.0)
    $e.InsertionPoint = $p
    $e.Layer = $it.layer
    $doc.SendCommand("_DRAWORDER`n_L`n`n_B`n")
    Start-Sleep -Milliseconds 800
    Write-Output ("넣음 $k : " + [System.IO.Path]::GetFileName($it.path) + " " + [math]::Round($e.Width) + " x " + [math]::Round($e.Height))
  }
  # 하나라도 실패하면 저장하지 않는다(원래 DWG 그대로 — 그림은 바깥 파일 연결로 남는다)
  if ($fail -gt 0) { Write-Output "실패가 있어 저장하지 않음"; exit 2 }
  # 바깥 파일을 가리키던 그림 개체는 지운다
  $del = @()
  for ($i = 0; $i -lt $ms.Count; $i++) { $o = $ms.Item($i); if ($o.ObjectName -eq 'AcDbRasterImage') { $del += $o } }
  foreach ($o in $del) { $o.Delete() }
  Write-Output ("지운 연결 그림: " + $del.Count)
  $doc.SendCommand("_-IMAGE`n_D`n*`n")
  Start-Sleep 2
  # OLE 테두리를 숨긴다 — 조각(1200 화소)으로 나눠 넣은 그림의 경계선이 보이지 않게(도면에 저장되는 설정)
  try { $doc.SetVariable("OLEFRAME", 0) } catch { Write-Output "OLEFRAME 설정 실패: $_" }
  $doc.Save()
  Write-Output "저장 완료"
} finally {
  if ($doc) { try { $doc.Close($false) } catch {} }
  try { $app.Quit() } catch {}
}
