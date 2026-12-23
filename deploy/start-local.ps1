#requires -Version 7.7
[CmdletBinding()]
param(
    [ValidateSet('up','down','status','logs','migrate','init-admin','restart-worker','probe','verify')]
    [string]$Action = 'up',
    [ValidateRange(1,65535)][int]$Port = 8000,
    [ValidatePattern('^[a-z][a-z0-9-]+$')][string]$Project = 'patientreplica-local',
    [string]$State = (Join-Path $HOME ".patientreplica/$Project")
)
$ErrorActionPreference = 'Stop'
$endpoint = docker context inspect --format '{{.Endpoints.docker.Host}}'
if ($LASTEXITCODE -ne 0 -or $endpoint -notmatch '^(npipe|unix)://' -or $env:DOCKER_HOST) {
    throw 'Use a local Docker Desktop context without DOCKER_HOST.'
}
$State = [IO.Path]::GetFullPath($State)
$mutex = $null
if ($Action -in 'up','init-admin','migrate','down') {
    $mutex = [Threading.Mutex]::new($false, "PatientReplica-$Project")
    try { $held = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held = $true }
    if (!$held) {
        $mutex.Dispose()
        throw 'Local project operation already in progress.'
    }
}
try {
$keys = Join-Path $State 'keys'
function Get-PasswordFile {
    $path = Join-Path $State 'first-admin.password'
    if ($env:PR_LOCAL_ADMIN_PASSWORD_FILE) {
        $path = $env:PR_LOCAL_ADMIN_PASSWORD_FILE
        if (![IO.Path]::IsPathFullyQualified($path) -or !(Test-Path -LiteralPath $path -PathType Leaf)) {
            throw 'PR_LOCAL_ADMIN_PASSWORD_FILE must be an existing absolute private file.'
        }
    }
    if (!(Test-Path -LiteralPath $path -PathType Leaf)) { return }
    $file = Get-Item -Force -LiteralPath $path
    # Never let a bind mount or the Docker build context contain the cleartext.
    $backend = Join-Path $PSScriptRoot '../apps/backend'
    foreach ($root in $keys, $backend, $PSScriptRoot) {
        $prefix = [IO.Path]::TrimEndingDirectorySeparator([IO.Path]::GetFullPath($root)) + [IO.Path]::DirectorySeparatorChar
        if ($file.FullName.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
            throw 'Keep the password file outside build, deployment and key directories.'
        }
    }
    for ($item = $file; $item; $item = $item.PSIsContainer ? $item.Parent : $item.Directory) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Use a direct private password file path without links.'
        }
    }
    return $file.FullName
}
if ($Action -in 'up','init-admin','migrate') { $passwordFile = Get-PasswordFile }
$settings = Join-Path $State 'compose.env'
$values = @{}
if (!(Test-Path -LiteralPath $settings)) {
    if ($Action -ne 'up') { throw 'Start the local project first.' }
    if (Test-Path -LiteralPath $keys) { throw 'Restore missing compose.env before proceeding.' }
    New-Item -ItemType Directory -Path $keys | Out-Null
    $rsa = [Security.Cryptography.RSA]::Create(2048)
    try {
        [IO.File]::WriteAllText((Join-Path $keys 'dev.key'), $rsa.ExportPkcs8PrivateKeyPem())
        [IO.File]::WriteAllText((Join-Path $keys 'dev.pub'), $rsa.ExportSubjectPublicKeyInfoPem())
    } finally { $rsa.Dispose() }
    $lines = foreach ($key in 'MYSQL_PASSWORD','PR_DEV_ROOT_PASSWORD','PR_REDIS_PASSWORD',
            'PR_BROKER_PASSWORD','CAPTCHA_SECRET','RATE_LIMIT_SECRET','CSRF_SECRET') {
        $bytes = [Security.Cryptography.RandomNumberGenerator]::GetBytes(32)
        "$key=$([Convert]::ToHexString($bytes))"
    }
    [IO.File]::WriteAllLines($settings, [string[]]$lines)
}
foreach ($line in [IO.File]::ReadLines($settings)) {
    if ($line -notmatch '^([A-Z_]+)=([A-F0-9]{64})$') { throw 'Invalid local compose.env' }
    $values[$Matches[1]] = $Matches[2]
}
$values.BACKEND_IMAGE = "patient-replica-backend:$Project"
$values.PR_LOCAL_ADMIN_REQUEST = ''
$values.PR_LOCAL_KEYS = $keys
$values.API_PORT = "$Port"
$pin = Join-Path $State 'mysql.pub'
$values.MYSQL_SERVER_PUBLIC_KEY = if (Test-Path -LiteralPath $pin) { [IO.File]::ReadAllText($pin).TrimEnd([char]0).TrimEnd() } else { '' }

function Invoke-LocalStack {
    Invoke-ComposeProcess -Arguments $args
}

function Invoke-ComposeProcess {
    param([string[]]$Arguments, [Security.SecureString]$Password)
    # Use a child-only environment, including for multiline PEM values.
    $info = [Diagnostics.ProcessStartInfo]::new('docker')
    $info.UseShellExecute = $false
    $info.WorkingDirectory = $PSScriptRoot
    foreach ($name in $values.Keys) { $info.Environment[$name] = [string]$values[$name] }
    foreach ($item in @('compose','--env-file',$settings,'-p',$Project,
            '-f','compose.backend.yaml','-f','compose.local.yaml') + $Arguments) {
        $info.ArgumentList.Add($item)
    }
    $info.RedirectStandardOutput = $true
    # Compose run -T otherwise consumes the launcher's pending console input.
    # Only the password hasher receives data. All other commands get EOF.
    $info.RedirectStandardInput = $true
    $info.StandardInputEncoding = [Text.UTF8Encoding]::new($false)
    $process = [Diagnostics.Process]::Start($info)
    try {
        if ($null -ne $Password) {
            $process.StandardInput.Write((ConvertFrom-SecureString $Password -AsPlainText))
        }
    } finally { $process.StandardInput.Close() }
    $output = $process.StandardOutput.ReadToEnd()
    $process.WaitForExit()
    if ($process.ExitCode -ne 0) { throw "Compose $($Arguments[0]) failed. Check the stack with -Action status or logs." }
    $output.TrimEnd()
}

function Get-FirstAdminHash {
    if ($passwordFile) {
        $plain = [IO.File]::ReadAllText($passwordFile).TrimEnd([char]13, [char]10)
        if (!$plain) { throw 'Empty first administrator password.' }
        $password = ConvertTo-SecureString $plain -AsPlainText -Force
        $plain = $null
    } else {
        $password = Read-Host 'Initial password for zyx_admin' -AsSecureString
    }
    try {
        $hash = Invoke-ComposeProcess -Password $password -Arguments @(
            'run','--rm','--no-deps','-T','api','python','-m','app.local_setup','hash')
        if (!$hash.StartsWith('$argon2id$')) { throw 'Invalid password hash.' }
        return $hash
    } finally { $password.Dispose() }
}

switch ($Action) {
    { $_ -in 'up','init-admin' } {
        Invoke-LocalStack build api
        Invoke-LocalStack up -d --wait mysql
        # MySQL can append a NUL terminator to its PEM file.
        $public = (Invoke-LocalStack exec -T mysql cat /var/lib/mysql/public_key.pem).TrimEnd([char]0).TrimEnd()
        if (!$values.MYSQL_SERVER_PUBLIC_KEY) {
            if ($public -notmatch '^-----BEGIN PUBLIC KEY-----') { throw 'Missing MySQL public key.' }
            [IO.File]::WriteAllText($pin, $public)
            $values.MYSQL_SERVER_PUBLIC_KEY = $public
        } elseif ($public -cne $values.MYSQL_SERVER_PUBLIC_KEY) {
            throw 'MySQL public key changed. Verify the volume before replacing the pin.'
        }
        $db = Invoke-LocalStack run --rm --no-deps -T api python -m app.local_setup state
        if ($db -eq 'outdated') {
            throw '数据库版本落后。请先停写、核对目标库并验证备份。已有账号首次升级 RBAC 不能直接运行 migrate，须明确指定 -x rbac_admin_id=ID。请按 deploy/README.md「已有开发库和恢复」操作。'
        }
        if ($Action -eq 'init-admin' -and $db -ne 'empty') {
            throw 'Cannot initialize. Account table is not empty or database is not migrated.'
        }
        if ($db -eq 'empty' -and $Action -eq 'up') {
            throw 'No accounts in existing database. Confirm explicitly with init-admin.'
        }
        if ($db -notin 'new','existing','empty') { throw 'Unable to determine database state.' }
        $request = $null
        try {
            if ($db -ne 'existing') {
                $hash = Get-FirstAdminHash
                if ($db -eq 'new') {
                    Invoke-LocalStack run --rm --no-deps -T api alembic upgrade head
                }
                $values.PR_LOCAL_ADMIN_REQUEST = [guid]::NewGuid().ToString('N')
                $request = Join-Path $keys "first-$($values.PR_LOCAL_ADMIN_REQUEST)"
                [IO.File]::WriteAllText($request, $hash, [Text.Encoding]::ASCII)
            }
            Invoke-LocalStack up -d --no-build --wait --wait-timeout 180
            if ($request -and (Invoke-LocalStack exec -T api python -m app.local_setup state) -ne 'existing') {
                throw 'Local admin was not created. Inspect the database before retrying.'
            }
        } finally {
            if ($request) { [IO.File]::Delete($request) }
        }
        Invoke-LocalStack exec -T api python -c "from urllib.request import urlopen; print(urlopen('http://127.0.0.1:8000/api/v1/health/ready').status)"
        Write-Host "API http://127.0.0.1:$Port/api/v1/health/ready"
    }
    'migrate' { Invoke-LocalStack run --rm --no-deps -T api alembic upgrade head }
    'restart-worker' { Invoke-LocalStack restart worker operation-log-worker ods-worker ods-recovery }
    'probe' { Invoke-LocalStack exec -T api python -c 'from app.workers.celery_app import probe; print(probe.delay().id)' }
    'verify' {
        $services = (Invoke-LocalStack ps --format json) -split '\r?\n' | ConvertFrom-Json
        foreach ($role in 'worker','operation-log-worker','ods-worker','ods-recovery') {
            $current = @($services | Where-Object Service -eq $role)
            if ($current.Count -ne 1 -or $current[0].State -ne 'running' -or $current[0].Health -ne 'healthy') {
                throw "$role is missing or unhealthy. Check status and logs."
            }
        }
        Invoke-LocalStack exec -T api sh -ec 'cd "$ODS_STORAGE_ROOT"; test -w . && test -x .'
        Invoke-LocalStack exec -T ods-worker sh -ec 'cd "$ODS_STORAGE_ROOT"; test -r . && test -x . && test ! -w .'
        $address = "http://127.0.0.1:$Port/api/v1"
        $ready = Invoke-RestMethod "$address/health/ready" -TimeoutSec 10
        if ($ready.data.database -ne 'ok') { throw 'Database is not ready.' }
        $captcha = Invoke-WebRequest "$address/login-captchas" -Method Post -TimeoutSec 10 `
            -Headers @{ Origin='http://127.0.0.1:5173' }
        if ($captcha.StatusCode -ne 201) { throw 'Captcha creation failed.' }
        $id = Invoke-LocalStack exec -T api python -c 'from app.workers.celery_app import probe; print(probe.delay().id)'
        for ($attempt = 0; $attempt -lt 10; $attempt++) {
            $recent = Invoke-LocalStack logs --no-color --tail 100 worker
            if ($recent.Contains("backend.probe[$id] succeeded")) {
                Write-Host "Database, captcha, Celery probe $id, worker health and ODS storage permissions passed."
                return
            }
            Start-Sleep -Seconds 1
        }
        throw "Worker did not report completion of $id."
    }
    'status' { Invoke-LocalStack ps }
    'logs' { Invoke-LocalStack logs --tail 60 api worker operation-log-worker ods-worker ods-recovery }
    'down' { Invoke-LocalStack down }
}
} finally {
    if ($mutex) { $mutex.ReleaseMutex(); $mutex.Dispose() }
}
