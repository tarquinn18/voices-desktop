param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
& $Python -m venv 'artifacts\voices-native-venv'
if ($LASTEXITCODE) { throw 'Python 3.12 x64 is required.' }
& 'artifacts\voices-native-venv\Scripts\python.exe' -m pip install -r (Join-Path $PSScriptRoot 'requirements.txt')
if ($LASTEXITCODE) { throw 'Could not install Windows client dependencies.' }
$modelDirectory = New-Item -ItemType Directory -Force 'artifacts\voices-models'
$modelOrigin = 'https://github.com/k2-fsa/sherpa-onnx/releases/download/speech-enhancement-models'
foreach ($model in @('gtcrn_simple.onnx', 'dpdfnet_baseline.onnx')) {
    $target = Join-Path $modelDirectory.FullName $model
    Invoke-WebRequest -Uri "$modelOrigin/$model" -OutFile "$target.part"
    Move-Item -LiteralPath "$target.part" -Destination $target -Force
}
