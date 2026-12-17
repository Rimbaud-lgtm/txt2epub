# TXT2EPUB Docker APK build script
Write-Host "=======================================================" -ForegroundColor Cyan
Write-Host "         TXT2EPUB Android APK Docker Build" -ForegroundColor Cyan
Write-Host "=======================================================" -ForegroundColor Cyan
Write-Host ""

$docker = "E:\Docker\DockerDesktop\resources\bin\docker.exe"
if (-not (Test-Path -LiteralPath $docker)) {
    $dockerCommand = Get-Command docker.exe -ErrorAction SilentlyContinue
    if ($dockerCommand) {
        $docker = $dockerCommand.Source
    } else {
        Write-Host "[ERROR] Docker CLI not found." -ForegroundColor Red
        exit 1
    }
}

Write-Host "[1/3] Checking Docker engine..." -ForegroundColor Yellow
& $docker info | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] Docker engine is not ready." -ForegroundColor Red
    exit 1
}

$appDir = $PSScriptRoot
Write-Host "[2/3] Starting Buildozer APK container..." -ForegroundColor Yellow
Write-Host "Workdir: $appDir"
Write-Host "First build downloads Android SDK/NDK and may take a while." -ForegroundColor Gray

$volume = $appDir + ":/home/user/hostcwd"
& $docker run --rm --workdir /home/user/hostcwd -v $volume -v buildozer_cache:/home/user/.buildozer -v gradle_cache:/root/.gradle -e BUILDOZER_WARN_ON_ROOT=0 kivy/buildozer android debug

$buildExit = $LASTEXITCODE
if ($buildExit -ne 0) {
    Write-Host "[ERROR] APK build failed. Exit code: $buildExit" -ForegroundColor Red
    exit $buildExit
}

Write-Host ""
Write-Host "=======================================================" -ForegroundColor Green
Write-Host " APK build completed." -ForegroundColor Green
Write-Host "Output: $appDir\bin" -ForegroundColor Green
Write-Host "=======================================================" -ForegroundColor Green
exit 0
