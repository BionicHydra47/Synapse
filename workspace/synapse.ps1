# Prefer the interpreter shipped with the local Codex runtime, even in a minimal shell.
$ErrorActionPreference = 'Stop'
$runtime = Join-Path $HOME '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'
if (-not (Test-Path -LiteralPath $runtime -PathType Leaf)) {
    $runtime = (Get-Command python.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
}
& $runtime -B -X utf8 (Join-Path $PSScriptRoot 'synapse.py') @args
exit $LASTEXITCODE
