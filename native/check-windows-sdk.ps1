param(
    [Parameter(Mandatory = $true)][string]$Archive,
    [Parameter(Mandatory = $true)][string]$LlvmMingw,
    [string]$SourceRoot = (Split-Path -Parent $PSScriptRoot),
    # Contains legacy.ailtr and the debug/release outputs of the strict telemetry build.
    [string]$TelemetryDirectory
)

$ErrorActionPreference = 'Stop'
if ([Environment]::OSVersion.Platform -ne 'Win32NT' -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
    Write-Output 'Native Windows x86-64 SDK execution NOT_RUN.'
    exit 77
}

function Assert-Equal($Actual, $Expected, [string]$Context) {
    if ($Actual -cne $Expected) {
        throw "$Context expected [$Expected], received [$Actual]."
    }
}

function Confirm-ChecksumFile([string]$Directory, [string]$ChecksumFile) {
    foreach ($line in Get-Content -LiteralPath $ChecksumFile) {
        if ($line -notmatch '^([a-f0-9]{64})  (.+)$') {
            throw "Invalid entry in $ChecksumFile."
        }
        $expected = $Matches[1]
        $name = $Matches[2]
        if ([IO.Path]::GetFileName($name) -cne $name) {
            throw "Invalid checksum filename $name."
        }
        $actual = (Get-FileHash -LiteralPath (Join-Path $Directory $name)).Hash.ToLowerInvariant()
        Assert-Equal $actual $expected "$name SHA-256"
        $name
    }
}

function Get-ImageHash([string]$Image) { (Get-FileHash -LiteralPath $Image).Hash }

function Write-Source([string]$Path, [string]$Content) {
    $absolute = Join-Path (Get-Location).Path $Path
    [IO.File]::WriteAllText($absolute, $Content + "`n", $utf8)
}

function Start-Program([string]$Executable, [string[]]$Arguments, [byte[]]$InputBytes) {
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = $Executable
    $start.WorkingDirectory = (Get-Location).Path
    # Windows passes one command line. Double backslashes before quotes and closing delimiters.
    $quoted = foreach ($argument in $Arguments) {
        '"' + (($argument -replace '(\\*)"', '$1$1\"') -replace '(\\+)$', '$1$1') + '"'
    }
    $start.Arguments = $quoted -join ' '
    $start.UseShellExecute = $false
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.StandardOutputEncoding = $utf8
    $start.StandardErrorEncoding = $utf8
    $process = [Diagnostics.Process]::Start($start)
    $output = $process.StandardOutput.ReadToEndAsync()
    $diagnostic = $process.StandardError.ReadToEndAsync()
    if ($InputBytes.Length -gt 0) { $process.StandardInput.BaseStream.Write($InputBytes, 0, $InputBytes.Length) }
    $process.StandardInput.Close()
    [PSCustomObject]@{
        Process = $process
        Output = $output
        Error = $diagnostic
    }
}

function Wait-Program($Job, [int]$ExpectedExit = 0) {
    try {
        if (!$Job.Process.WaitForExit(300000)) {
            $Job.Process.Kill()
            throw "Timeout running $($Job.Process.StartInfo.FileName)."
        }
        $output = $Job.Output.GetAwaiter().GetResult()
        $diagnostic = $Job.Error.GetAwaiter().GetResult()
        $call = "$($Job.Process.StartInfo.FileName) $($Job.Process.StartInfo.Arguments)"
        Assert-Equal $Job.Process.ExitCode $ExpectedExit "$call`n$output$diagnostic`nExit status"
        [PSCustomObject]@{ Output = $output; Error = $diagnostic }
    } finally {
        $Job.Process.Dispose()
    }
}

function Invoke-Program([string]$Executable, [string[]]$Arguments, [int]$ExpectedExit = 0, [byte[]]$InputBytes) {
    Wait-Program (Start-Program $Executable $Arguments $InputBytes) $ExpectedExit
}

$Archive = (Resolve-Path -LiteralPath $Archive).Path
$LlvmMingw = (Resolve-Path -LiteralPath $LlvmMingw).Path
if ($TelemetryDirectory) { $TelemetryDirectory = (Resolve-Path -LiteralPath $TelemetryDirectory).Path }
$manifest = (Resolve-Path -LiteralPath (Join-Path $SourceRoot 'compiler/ailang.toml')).Path
$utf8 = New-Object Text.UTF8Encoding($false, $true)
$work = Join-Path ([IO.Path]::GetTempPath()) ("ailang-native-" + [Guid]::NewGuid().ToString('N'))
$sdk = Join-Path $work 'AILang SDK'
$app = Join-Path $work 'внешнее приложение'
$pathBefore = $env:Path
$env:Path = "$LlvmMingw\bin;$pathBefore"
$windows = 'x86_64-pc-windows-msvc'

New-Item -ItemType Directory -Path "$app\src", "$app\tests\арифметика" | Out-Null
Push-Location $app
try {
    $version = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
    Write-Output "Host $($version.ProductName), build $($version.CurrentBuild).$($version.UBR), $windows"
    $outerNames = @(Confirm-ChecksumFile (Split-Path -Parent $Archive) "$Archive.sha256")
    Assert-Equal ($outerNames -join ',') (Split-Path -Leaf $Archive) 'Archive checksum entry'
    Expand-Archive -LiteralPath $Archive -DestinationPath $sdk
    $sdkNames = @(Confirm-ChecksumFile $sdk (Join-Path $sdk 'SHA256SUMS'))
    [Array]::Sort($sdkNames, [StringComparer]::Ordinal)
    Assert-Equal ($sdkNames -join ',') 'ailang-build.exe,ailang-ffi-launch.exe,ailang-fmt.exe,ailang.exe,ailangc.exe,libailang-ffi.dll' 'SDK checksum entries'
    Get-Content -LiteralPath (Join-Path $sdk 'build-info.tsv')

    $cli = Join-Path $sdk 'ailang.exe'
    $compiler = Join-Path $sdk 'ailangc.exe'
    $formatter = Join-Path $sdk 'ailang-fmt.exe'
    $targetRow = (Invoke-Program $cli @('targets')).Output -split '\r?\n' |
        Where-Object { $_.StartsWith("$windows`t") }
    $columns = $targetRow -split '\t'
    Assert-Equal $columns[11] 'available' 'Windows runner'
    Assert-Equal $columns[12] 'available' 'Windows SDK'

    Write-Source 'ailang.toml' @'
[package]
name = "sdk-client"
version = "0.1.0"
mode = "raw"
'@
    Write-Source 'src\main.ail' @'
import { writeI64 } from "std/io";
const size = argument(1, 10000);
if (size !== 13 || memory[10006] !== 32) { fail(); }
writeI64(10100, 42);
write("\n");
'@
    Write-Source 'tests\арифметика\check.ail' 'if (-7 % 3 !== -1) { fail(); }'
    Invoke-Program $cli @('compile', 'src/main.ail', 'direct.exe') | Out-Null
    Assert-Equal (Invoke-Program "$app\direct.exe" @('раз два')).Output "42`n" 'Direct Win64 execution'
    $plan = (Invoke-Program $cli @('plan', '--release')).Output | ConvertFrom-Json
    Assert-Equal $plan.host $windows 'Build plan host'
    Assert-Equal $plan.target $windows 'Build plan target'
    if (!$plan.steps[-1].outputs[0].EndsWith('/внешнее приложение/target/release/sdk-client.exe')) {
        throw 'Unexpected output in Windows build plan.'
    }

    $arguments = @('build', '--release')
    $first = Start-Program $cli $arguments
    $second = Start-Program $cli $arguments
    Wait-Program $first | Out-Null
    Wait-Program $second | Out-Null
    $artifact = Join-Path $app 'target\release\sdk-client.exe'
    $hash = Get-ImageHash $artifact
    $mtime = (Get-Item -LiteralPath $artifact).LastWriteTimeUtc
    Invoke-Program $cli $arguments | Out-Null
    Assert-Equal (Get-ImageHash $artifact) $hash 'Cached application SHA-256'
    Assert-Equal (Get-Item -LiteralPath $artifact).LastWriteTimeUtc $mtime 'Cached application modification time'
    Assert-Equal (Invoke-Program $cli @('run', '--release', '--', 'раз два')).Output "42`n" 'Package execution'
    $test = (Invoke-Program $cli @('test', '--release')).Error -split '\r?\n'
    if ('PASS арифметика/check.ail' -cnotin $test -or '1 passed, 0 failed' -cnotin $test) {
        throw "Unexpected package test result: $test"
    }
    $formatted = (Invoke-Program $formatter @('script', 'src/main.ail', 'src/main.ail')).Output
    if (!$formatted) { throw 'Windows formatter produced no output.' }
    [IO.File]::WriteAllText((Join-Path $app 'formatted.ail'), $formatted, $utf8)
    $again = (Invoke-Program $formatter @('script', 'formatted.ail', 'src/main.ail')).Output
    Assert-Equal $again $formatted 'Formatter idempotence'
    [IO.File]::AppendAllText((Join-Path $app 'src\main.ail'), "missingFunction();`n", $utf8)
    Invoke-Program $cli $arguments 2 | Out-Null
    Assert-Equal (Get-ImageHash $artifact) $hash 'Retained application SHA-256'
    Write-Output 'PASS archive, compile, plan, parallel build, cache, run, test, format and failure preservation'

    New-Item -ItemType Directory -Path 'нативный код' | Out-Null
    Write-Source 'ailang.toml' @'
[package]
name = "sdk-client"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/ffi-bytes"]
[ffi]
bridge = "toolchain"
[ffi.adapters]
upper = { source = "нативный код/верх.c", library = "libupper.dll" }
suffix = { source = "нативный код/окончание.cpp", library = "libsuffix.dll" }
'@
    Write-Source 'нативный код\верх.c' @'
#include <stddef.h>
#include <stdint.h>

__declspec(dllexport) int64_t ailang_bytes_v1(
    const uint8_t *input, size_t size, uint8_t *output, size_t capacity)
{
    if (size > capacity) return -28;
    for (size_t index = 0; index < size; index++)
        output[index] = (uint8_t)(input[index] - 'a' + 'A');
    return (int64_t)size;
}
'@
    Write-Source 'нативный код\окончание.cpp' @'
#include <cstddef>
#include <cstdint>

extern "C" __declspec(dllexport) std::int64_t ailang_bytes_v1(
    const std::uint8_t *, std::size_t, std::uint8_t *output, std::size_t capacity)
{
    if (capacity == 0) return -28;
    output[0] = '!';
    return 1;
}
'@
    Write-Source 'src\main.ail' @'
import { freeze } from "std/bytes";
import { Arguments } from "std/cli";
import { callBytes } from "std/ffi-bytes";
const input = Bytes("abc");
const output = Buffer.bytes(4);
if (callBytes(Bytes("upper"), input, 0, 3, use output, 3) !== 3
    || callBytes(Bytes("suffix"), input, 0, 1, use output, 1) !== 1
    || freeze(give output) !== Bytes("ABC!")) { fail(); }
const args = new Arguments();
const first = args.get(1);
if (first.present()) {
    const second = args.get(2);
    const third = args.get(3);
    if (first.bytes() !== Bytes("раз два") || second.bytes() !== Bytes("")
        || third.bytes() !== Bytes("a\"b\\c")) { fail(); }
}
write("native adapters ok\n");
'@
    Copy-Item -LiteralPath 'src\main.ail' -Destination 'tests\арифметика\check.ail'
    foreach ($profile in @('debug', 'release')) {
        $flags = @()
        if ($profile -eq 'release') { $flags = @('--release') }
        $test = (Invoke-Program $cli (@('test') + $flags)).Error -split '\r?\n'
        if ('PASS арифметика/check.ail' -cnotin $test -or '1 passed, 0 failed' -cnotin $test) {
            throw "Unexpected FFI test result: $test"
        }
        Invoke-Program $cli (@('build') + $flags) | Out-Null
        $entry = Join-Path $app "target\$profile\sdk-client.exe"
        if ((Get-Item -LiteralPath $entry).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "$entry must be an ordinary executable."
        }
        $argsForApp = @('раз два', '', 'a"b\c')
        Assert-Equal (Invoke-Program $entry $argsForApp).Output "native adapters ok`n" "C/C++ $profile direct execution"
        Assert-Equal (Invoke-Program $cli (@('run') + $flags + @('--') + $argsForApp)).Output "native adapters ok`n" "C/C++ $profile package execution"
        Write-Output "PASS Windows native C and C++ FFI $profile"
    }

    if ($TelemetryDirectory) {
        $trace = [IO.File]::ReadAllBytes((Join-Path $TelemetryDirectory 'legacy.ailtr'))
        $truncated = $trace[0..($trace.Length - 2)]
        foreach ($profile in @('debug', 'release')) {
            $image = Join-Path $TelemetryDirectory "$profile\telemetry-normalizer.exe"
            $complete = Invoke-Program $image -InputBytes $trace
            Assert-Equal $complete.Output "230 1`n" "Telemetry $profile migration result"
            Assert-Equal ($complete.Error -replace "`r`n", "`n") `
                "platform windows/x86_64`nmigration sensor.reading@1->2:toTenths`ndirective spelling: #[endif]`n" "Telemetry $profile migration trace"
            $incomplete = Invoke-Program $image -ExpectedExit 2 -InputBytes $truncated
            Assert-Equal $incomplete.Output '' "Telemetry $profile truncated output"
            Assert-Equal ($incomplete.Error -replace "`r`n", "`n") `
                "platform windows/x86_64`nuncaught exception: -2001`n" "Telemetry $profile truncated trace"
            Write-Output "PASS Windows native telemetry $profile valid and truncated AILTR, SHA-256 $(Get-ImageHash $image)"
        }
    } else {
        Write-Output 'Windows native telemetry NOT_RUN.'
    }

    $stage2 = Join-Path $sdk 'stage2.exe'
    $stage3 = Join-Path $sdk 'stage3.exe'
    $stageFlags = @('--package', '--manifest-path', $manifest, '--target', 'native', '-o')
    Invoke-Program $compiler ($stageFlags + $stage2) | Out-Null
    Invoke-Program $stage2 ($stageFlags + $stage3) | Out-Null
    $stageHash = Get-ImageHash $stage2
    Assert-Equal (Get-ImageHash $stage3) $stageHash 'Stage 2/3 SHA-256'
    Write-Output "PASS Windows native stages 2 and 3, SHA-256 $stageHash"
} finally {
    Pop-Location
    $env:Path = $pathBefore
    Remove-Item -LiteralPath $work -Recurse -Force
}
