$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    & "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 /r:System.Windows.Forms.dll /out:Personal-TTS.exe app\PersonalTTS.cs
    if ($LASTEXITCODE -ne 0) { throw "Launcher build failed" }
} finally { Pop-Location }
