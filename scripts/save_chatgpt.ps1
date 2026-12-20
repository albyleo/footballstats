# Local Windows backup only. The web server never imports this credential.
[CmdletBinding()]
param([switch]$Check)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Richiesto Windows. Su altri sistemi Export-Clixml non protegge il segreto con DPAPI.'
}

$folder = Join-Path (Split-Path -Parent $PSScriptRoot) '.secrets'
$idPath = Join-Path $folder 'chatgpt-client-id.txt'
$backup = Join-Path $folder 'chatgpt.xml'
if (-not (Test-Path -LiteralPath $idPath -PathType Leaf)) {
    throw 'Salva solo il Client ID in .secrets/chatgpt-client-id.txt prima di continuare.'
}
foreach ($item in @($folder, $idPath, $backup)) {
    if ((Test-Path -LiteralPath $item) -and
        ((Get-Item -Force -LiteralPath $item).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Usa una cartella locale senza collegamenti simbolici.'
    }
}
$client = [guid]::ParseExact((Get-Content -Raw -LiteralPath $idPath).Trim(), 'D').ToString()
if (-not $Check) {
    if (Test-Path -LiteralPath $backup) {
        throw 'Copia esistente. Per verificarla esegui lo script con -Check.'
    }
    $secret = Read-Host "Client Secret di ChatGPT per ID ...$($client.Substring(31))" -AsSecureString
    try {
        if ($secret.Length -eq 0) { throw 'Il Client Secret e vuoto.' }
        $credential = [System.Management.Automation.PSCredential]::new($client, $secret)
        Export-Clixml -InputObject $credential -LiteralPath $backup -NoClobber
    } finally {
        $secret.Dispose()
    }
}
$stored = Import-Clixml -LiteralPath $backup
if ($stored -isnot [System.Management.Automation.PSCredential]) {
    throw 'Formato della copia non valido.'
}
try {
    if ($stored.UserName -ne $client -or $stored.Password.Length -eq 0) {
        throw 'La copia non corrisponde al Client ID oppure e vuota.'
    }
    Write-Output 'Copia locale leggibile con questo account Windows. Validita OAuth da verificare in ChatGPT.'
} finally {
    $stored.Password.Dispose()
}
