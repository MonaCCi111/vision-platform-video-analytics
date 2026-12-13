$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$path = Join-Path $root '.env'
if (Test-Path -LiteralPath $path) {
    throw "Файл .env уже существует: $path"
}

$random = [Security.Cryptography.RandomNumberGenerator]::Create()
function New-Secret {
    param([int]$Size = 32, [switch]$Base64)
    $bytes = New-Object byte[] $Size
    $random.GetBytes($bytes)
    if ($Base64) {
        return [Convert]::ToBase64String($bytes)
    }
    return [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
}

try {
    $adminPassword = New-Secret -Size 16
    $lines = @(
        'POSTGRES_DB=parktrack'
        'POSTGRES_USER=parktrack'
        "POSTGRES_PASSWORD=$(New-Secret)"
        "JWT_SECRET=$(New-Secret)"
        "API_TOKEN=$(New-Secret)"
        'MINIO_ROOT_USER=parktrack'
        "MINIO_ROOT_PASSWORD=$(New-Secret)"
        'SNAPSHOT_S3_BUCKET=parktrack-snapshots'
        'SNAPSHOT_ENCRYPTION_KEY_ID=local-1'
        "SNAPSHOT_ENCRYPTION_KEY_BASE64=$(New-Secret -Base64)"
        'DEMO_ADMIN_EMAIL=admin@parktrack-demo.com'
        "DEMO_ADMIN_PASSWORD=$adminPassword"
    )
    $stream = [IO.File]::Open($path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
    try {
        $bytes = [Text.Encoding]::ASCII.GetBytes(($lines -join "`n") + "`n")
        $stream.Write($bytes, 0, $bytes.Length)
    } finally {
        $stream.Dispose()
    }
    Write-Output 'Создан .env. Логин и пароль администратора записаны в DEMO_ADMIN_EMAIL и DEMO_ADMIN_PASSWORD.'
} finally {
    $random.Dispose()
}
