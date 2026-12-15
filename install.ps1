param(
    [string]$Repo = "https://github.com/2216100013/football-match-predictor.git"
)
$ErrorActionPreference = "Stop"
$dest = Join-Path $env:USERPROFILE ".dsh\skills\football-match-predictor"

if (Test-Path (Join-Path $dest "SKILL.md")) {
    Write-Host "Already installed at $dest"
    Write-Host "Update with: git -C `"$dest`" pull"
    exit 0
}

$src = $PSScriptRoot
if (Test-Path (Join-Path $src "SKILL.md")) {
    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    Copy-Item (Join-Path $src "SKILL.md") $dest -Force
    Copy-Item (Join-Path $src "scripts") (Join-Path $dest "scripts") -Recurse -Force
    Copy-Item (Join-Path $src "README.md") $dest -Force
    Write-Host "Installed from local folder to $dest"
} else {
    New-Item -ItemType Directory -Force -Path (Split-Path $dest) | Out-Null
    git clone $Repo $dest
    Write-Host "Installed from $Repo to $dest"
}

Write-Host "Restart DSH or open a new session; the skill is named 'football-match-predictor'."
