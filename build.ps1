# build.ps1 — regenerate BOTH distribution zips for reflect (Windows).
#
# Run from this folder:    pwsh ./build.ps1     (or)    powershell -File build.ps1
#
# WSL/Linux/macOS counterpart: build.sh. Both emit the same MEMBERS with byte-identical CONTENT.
# The raw archive bytes are not meant to be identical (entry timestamps, sort order, external
# attributes differ by platform between the two builders. Keep the fixed file lists and the two
# globbed directories below in sync with build.sh.
#
# Emits two DIFFERENT, NON-INTERCHANGEABLE artifacts:
#   1. reflect-plugin.zip — Claude Code and Codex CLI plugin (.claude-plugin/plugin.json +
#      .codex-plugin/plugin.json + commands/ + skills/).
#   2. reflect.zip        — Claude desktop app / claude.ai Skills upload (single top-level
#                               reflect/ folder with SKILL.md inside; no commands/ or codex/prompts).
#
# MANIFEST SHAPE — fixed list + two globs, mirroring build.sh:
#   - `skills/reflect/SKILL.md`, `agents/openai.yaml`, and `scripts/reflect.py` are fixed,
#     named, required files — missing any one fails the build, naming it.
#   - `scripts/reflect_lib/**/*.py` and `references/*.md` are each a whole set of files a
#     library and reference files may grow over time, so this script does not hardcode every
#     filename. Both sets are discovered by glob at build time instead — the builder walks
#     `assets/templates/**` rather than naming every template file. Either glob returning zero
#     files FAILS the build loudly, which is the correct outcome when a required directory is missing.

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

# Atomic swap uses MoveFileEx with
# MOVEFILE_REPLACE_EXISTING lands the finished .partial file over the target the same way
# build.sh's os.replace() does on Windows CPython, so both builders finish a successful build the
# same atomic way and leave the previous zip untouched on any failure.
Add-Type -Namespace ReflectBuild -Name NativeFile -MemberDefinition @'
[DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
public static extern bool MoveFileEx(string lpExistingFileName, string lpNewFileName, uint dwFlags);
'@
$MOVEFILE_REPLACE_EXISTING = 1

$fwd = [char]47
$bs  = [char]92

# PREFLIGHT every source before opening anything, then write to a temp path and rename into place
# only on success. Existence alone is not a preflight: a source must exist, be a regular file, and
# open for reading; a stale .partial must be a plain file before it's treated as ours to reuse.
function New-Zip($outPath, $pairs) {
    foreach ($pair in $pairs) {
        $src = Join-Path $root ($pair.Src.Replace($fwd, $bs))
        if (-not (Test-Path $src))                { throw "build.ps1: missing file: $($pair.Src)" }
        if (-not (Test-Path $src -PathType Leaf))  { throw "build.ps1: not a regular file: $($pair.Src)" }
        try {
            $probe = [System.IO.File]::Open($src, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::Read)
            $probe.Close()
        } catch {
            throw "build.ps1: unreadable file: $($pair.Src) ($($_.Exception.Message))"
        }
    }
    if ((Test-Path $outPath) -and -not (Test-Path $outPath -PathType Leaf)) {
        throw "build.ps1: output path is not a regular file: $(Split-Path $outPath -Leaf)"
    }
    $tmpPath = "$outPath.partial"
    if (Test-Path $tmpPath) {
        if (-not (Test-Path $tmpPath -PathType Leaf)) {
            throw "build.ps1: temp path is not a regular file: $(Split-Path $tmpPath -Leaf)"
        }
        [System.IO.File]::Delete($tmpPath)
    }
    $fs  = $null
    $arc = $null
    $replaced = $false
    try {
        $fs  = [System.IO.File]::Open($tmpPath, [System.IO.FileMode]::CreateNew)
        $arc = New-Object System.IO.Compression.ZipArchive($fs, [System.IO.Compression.ZipArchiveMode]::Create)
        foreach ($pair in $pairs) {
            $src = Join-Path $root ($pair.Src.Replace($fwd, $bs))
            $entry = $arc.CreateEntry($pair.Arc, [System.IO.Compression.CompressionLevel]::Optimal)
            $es = $entry.Open()
            $bytes = [System.IO.File]::ReadAllBytes($src)
            $es.Write($bytes, 0, $bytes.Length)
            $es.Close()
        }
        $arc.Dispose(); $arc = $null
        $fs.Close();    $fs  = $null
        if (-not [ReflectBuild.NativeFile]::MoveFileEx($tmpPath, $outPath, $MOVEFILE_REPLACE_EXISTING)) {
            $err = [System.Runtime.InteropServices.Marshal]::GetLastWin32Error()
            throw "build.ps1: could not move $(Split-Path $tmpPath -Leaf) into place (Win32 error $err)"
        }
        $replaced = $true
    } finally {
        if ($null -ne $arc) { try { $arc.Dispose() } catch { } }
        if ($null -ne $fs)  { try { $fs.Close() }   catch { } }
        if (-not $replaced) {
            try { [System.IO.File]::Delete($tmpPath) } catch { }
        }
    }
}

# Claude Code/Codex plugin zip: arcname == source path. Fixed files only; the two globbed sets are
# appended below.
$pluginSrc = @(
    '.claude-plugin/plugin.json',
    '.codex-plugin/plugin.json',
    'LICENSE',
    'README.md',
    'commands/reflect.md',
    'skills/reflect/SKILL.md',
    'skills/reflect/agents/openai.yaml',
    'skills/reflect/scripts/reflect.py'
)
$pluginPairs = [System.Collections.Generic.List[object]]::new()
foreach ($p in $pluginSrc) { $pluginPairs.Add([pscustomobject]@{ Src = $p; Arc = $p }) }

# Skills-upload zip: source -> arcname under reflect/. Only what ships inside
# skills/reflect/ — no .claude-plugin, no commands/, no codex/prompts.
$skillFixed = @(
    'skills/reflect/SKILL.md',
    'skills/reflect/agents/openai.yaml',
    'skills/reflect/scripts/reflect.py'
)
$skillPairs = [System.Collections.Generic.List[object]]::new()
$skillPairs.Add([pscustomobject]@{ Src = 'LICENSE'; Arc = 'reflect/LICENSE' })
foreach ($p in $skillFixed) {
    $arc = 'reflect/' + $p.Substring('skills/reflect/'.Length)
    $skillPairs.Add([pscustomobject]@{ Src = $p; Arc = $arc })
}

# Preflight: any *.py sitting directly under scripts/ that isn't reflect.py is a required file the
# fixed list above doesn't know about yet (reflect_lib/*.py is globbed separately below and always
# included, so files actually inside that subdirectory are not flagged here).
$skillDir = Join-Path $root 'skills/reflect'.Replace($fwd, $bs)
$scriptsDir = Join-Path $skillDir 'scripts'
$unlisted = [System.Collections.Generic.List[string]]::new()
if (Test-Path $scriptsDir -PathType Container) {
    Get-ChildItem -Path $scriptsDir -Filter '*.py' -File | ForEach-Object {
        $rel = $_.FullName.Substring($root.Length + 1).Replace($bs, $fwd)
        if ($rel -ne 'skills/reflect/scripts/reflect.py') {
            $unlisted.Add($rel)
        }
    }
}
if ($unlisted.Count -gt 0) {
    $msg = "build.ps1: file(s) directly under scripts/ not present in the fixed manifest:`n"
    foreach ($f in $unlisted) { $msg += "  $f`n" }
    $msg += "build.ps1: add each to `$pluginSrc/`$skillFixed in BOTH build.ps1 and build.sh, or " + `
            "move it into scripts/reflect_lib/ if it belongs to the globbed library."
    throw $msg
}

# GLOB 1: scripts/reflect_lib/**/*.py — library modules. Fails loudly if the directory is
# missing or empty rather than shipping a silently smaller zip.
$libDir = Join-Path $scriptsDir 'reflect_lib'
$libFiles = @()
if (Test-Path $libDir -PathType Container) {
    $libFiles = Get-ChildItem -Path $libDir -Recurse -File -Filter '*.py' |
        ForEach-Object { $_.FullName.Substring($root.Length + 1).Replace($bs, $fwd) } |
        Sort-Object
}
if (-not $libFiles -or $libFiles.Count -eq 0) {
    throw "build.ps1: no files found under skills/reflect/scripts/reflect_lib/*.py " + `
          "-- the library directory must be present before building."
}

# GLOB 2: references/*.md — reference docs. Same fail-loudly rule. Non-recursive: this
# skill's references/ has no subdirectories in the planned layout.
$refsDir = Join-Path $skillDir 'references'
$refFiles = @()
if (Test-Path $refsDir -PathType Container) {
    $refFiles = Get-ChildItem -Path $refsDir -File -Filter '*.md' |
        ForEach-Object { $_.FullName.Substring($root.Length + 1).Replace($bs, $fwd) } |
        Sort-Object
}
if (-not $refFiles -or $refFiles.Count -eq 0) {
    throw "build.ps1: no files found under skills/reflect/references/*.md " + `
          "-- the references directory must be present before building."
}

foreach ($t in $libFiles + $refFiles) {
    $pluginPairs.Add([pscustomobject]@{ Src = $t; Arc = $t })
    $arc = 'reflect/' + $t.Substring('skills/reflect/'.Length)
    $skillPairs.Add([pscustomobject]@{ Src = $t; Arc = $arc })
}

$pluginZip = Join-Path $root 'reflect-plugin.zip'
$skillZip  = Join-Path $root 'reflect.zip'
New-Zip $pluginZip $pluginPairs
New-Zip $skillZip  $skillPairs

Write-Output "Generated:"
Write-Output "  $pluginZip   (Claude Code plugin / marketplace)"
Write-Output "  $skillZip    (Claude desktop app / claude.ai Skills upload)"
