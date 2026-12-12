param(
    [string]$Database,
    [string]$PersonalDatabase
)

$python = Get-ChildItem -Path "$PSScriptRoot\..\ai-toolkit\.uv\python\cpython-3.12.*-windows-x86_64-none\python.exe" -File |
    Select-Object -First 1 -ExpandProperty FullName
if (-not $python) {
    throw 'The bundled Python 3.12 executable could not be found.'
}
$launchArgs = @('--gui')
if ($Database) { $launchArgs += @('--db', $Database) }
if ($PersonalDatabase) { $launchArgs += @('--personal-db', $PersonalDatabase) }
& $python -X utf8 -B (Join-Path (Split-Path $PSScriptRoot -Parent) 'maeve.py') @launchArgs
exit $LASTEXITCODE
