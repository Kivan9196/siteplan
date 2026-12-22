# Requires a Windows code signing certificate. Never takes a PFX or password.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Exe,
    [string]$Thumbprint,
    [string]$TimeServer,
    [ValidateSet('CurrentUser','LocalMachine')][string]$Store='CurrentUser',
    [string]$SignTool,
    [switch]$CheckOnly
)
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
$source=Get-Item -LiteralPath $Exe
if ($source.Extension -ne '.exe' -or $source.PSIsContainer -or
    ($source.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Expected a regular EXE file.' }
function Confirm-ReleaseSignature([string]$File) {
    $sig=Get-AuthenticodeSignature -LiteralPath $File
    if ($sig.Status -ne 'Valid' -or !$sig.TimeStamperCertificate -or !$sig.SignerCertificate -or
        $sig.SignerCertificate.Thumbprint -ne $Thumbprint) { throw "Invalid signature, missing timestamp or unexpected publisher ($($sig.Status))." }
    & $SignTool verify /pa /all /v $File
    if ($LASTEXITCODE -ne 0) { throw 'SignTool verification failed.' }
}
if ($Thumbprint -notmatch '^[0-9a-f]{40}$') { throw 'Specify the exact certificate thumbprint from the selected Windows store.' }
if (!$SignTool) {
    $kits=Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Windows Kits\10\bin'
    $SignTool=Get-ChildItem -Path "$kits\*\x64\signtool.exe" -File -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (!$SignTool -or !(Test-Path -LiteralPath $SignTool -PathType Leaf)) { throw 'Install Windows SDK Signing Tools.' }
$SignTool=(Get-Item -LiteralPath $SignTool).FullName
$toolSig=Get-AuthenticodeSignature -LiteralPath $SignTool
if ($toolSig.Status -ne 'Valid' -or $toolSig.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation,') {
    throw 'Expected a Microsoft signed Windows SDK SignTool.'
}
if ($CheckOnly) {
    Confirm-ReleaseSignature $source.FullName
    Get-FileHash -LiteralPath $source.FullName -Algorithm SHA256
    return
}
if ((Get-AuthenticodeSignature -LiteralPath $source.FullName).Status -ne 'NotSigned') { throw 'Expected an unsigned input.' }
$cert=Get-Item -LiteralPath "Cert:\$Store\My\$Thumbprint"
$now=Get-Date
if (!$cert.HasPrivateKey -or $cert.NotBefore -gt $now -or $cert.NotAfter -le $now -or
    '1.3.6.1.5.5.7.3.3' -notin @($cert.Extensions | Where-Object { $_.Oid.Value -eq '2.5.29.37' } | ForEach-Object { $_.EnhancedKeyUsages } | ForEach-Object { $_.Value }) -or
    !$cert.Verify()) { throw 'A trusted, current code-signing certificate with a private key is required.' }
$uri=[Uri]$TimeServer
if (!$uri.IsAbsoluteUri -or $uri.Scheme -ne 'https' -or $uri.UserInfo -or $uri.Fragment -or $uri.Query) {
    throw 'Specify the HTTPS RFC 3161 endpoint published by the timestamp authority.'
}
$dest=Join-Path $source.DirectoryName ($source.BaseName+'.signed.exe')
if (Test-Path -LiteralPath $dest) { throw 'Signed target exists. Choose a fresh build directory.' }
$stage=Join-Path $source.DirectoryName ([Guid]::NewGuid().ToString('N')+'.exe')
[IO.File]::Copy($source.FullName,$stage,$false)
try {
    $options=@('sign','/fd','SHA256','/sha1',$Thumbprint,'/s','My','/tr',$TimeServer,'/td','SHA256')
    if ($Store -eq 'LocalMachine') { $options+='/sm' }
    & $SignTool @options $stage
    if ($LASTEXITCODE -ne 0) { throw 'Signing failed.' }
    Confirm-ReleaseSignature $stage
    [IO.File]::Move($stage,$dest)
    Get-FileHash -LiteralPath $dest -Algorithm SHA256
} finally {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage }
}
