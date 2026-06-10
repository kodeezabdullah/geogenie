# deploy.ps1 — copy the geogenie plugin folder into the QGIS plugins directory.
# Run this at the end of every phase to redeploy:
#   powershell -ExecutionPolicy Bypass -File deploy.ps1
#
# QGIS stores per-version profiles under %APPDATA%\QGIS\QGIS<major>. QGIS 3.x
# uses QGIS3 and QGIS 4.x uses QGIS4. This script deploys to every QGIS<n>
# default profile that exists so the plugin appears regardless of which QGIS
# version is launched.

$ErrorActionPreference = "Stop"

$sourcePluginDirectory = Join-Path $PSScriptRoot "geogenie"

if (-not (Test-Path $sourcePluginDirectory)) {
    Write-Error "Source plugin folder not found: $sourcePluginDirectory"
    exit 1
}

# Patterns excluded from deployment: build caches, VCS data.
$excludedDirectoryNames = @("__pycache__", ".git")

function Copy-PluginTo {
    param([string] $destinationPluginDirectory)

    if (Test-Path $destinationPluginDirectory) {
        Remove-Item -Recurse -Force $destinationPluginDirectory
    }
    New-Item -ItemType Directory -Force -Path $destinationPluginDirectory | Out-Null

    Get-ChildItem -Path $sourcePluginDirectory -Recurse | Where-Object {
        $relativePath = $_.FullName.Substring($sourcePluginDirectory.Length).TrimStart('\')
        $pathSegments = $relativePath -split '\\'
        $isExcluded = $false
        foreach ($segment in $pathSegments) {
            if ($excludedDirectoryNames -contains $segment) {
                $isExcluded = $true
                break
            }
        }
        -not $isExcluded
    } | ForEach-Object {
        $relativePath = $_.FullName.Substring($sourcePluginDirectory.Length).TrimStart('\')
        $targetPath = Join-Path $destinationPluginDirectory $relativePath
        if ($_.PSIsContainer) {
            New-Item -ItemType Directory -Force -Path $targetPath | Out-Null
        }
        else {
            $targetParent = Split-Path $targetPath -Parent
            if (-not (Test-Path $targetParent)) {
                New-Item -ItemType Directory -Force -Path $targetParent | Out-Null
            }
            Copy-Item -Path $_.FullName -Destination $targetPath -Force
        }
    }

    Write-Host "Deployed GeoGenie to: $destinationPluginDirectory"
    Get-ChildItem -Path $destinationPluginDirectory | Select-Object -ExpandProperty Name
}

$qgisRootDirectory = Join-Path $env:APPDATA "QGIS"
$deployedAnywhere = $false

foreach ($versionDirectory in Get-ChildItem -Path $qgisRootDirectory -Directory -Filter "QGIS*" -ErrorAction SilentlyContinue) {
    $defaultProfileDirectory = Join-Path $versionDirectory.FullName "profiles\default"
    if (Test-Path $defaultProfileDirectory) {
        $destinationPluginDirectory = Join-Path $defaultProfileDirectory "python\plugins\geogenie"
        Copy-PluginTo -destinationPluginDirectory $destinationPluginDirectory
        $deployedAnywhere = $true
    }
}

if (-not $deployedAnywhere) {
    Write-Warning "No QGIS default profile found under $qgisRootDirectory - nothing deployed."
}
