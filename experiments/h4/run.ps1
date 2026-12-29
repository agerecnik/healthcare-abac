# A separate project also isolates interrupted and simultaneous runs.
$ErrorActionPreference = 'Stop'
$project = "healthcare-abac-h4-$([Guid]::NewGuid().ToString('N'))"
$compose = @('compose', '-p', $project, '-f', 'compose.base.yaml',
             '-f', 'tests/overrides.yaml', '-f', 'experiments/h4/compose.yaml')

Push-Location (Join-Path $PSScriptRoot '../..')
try {
    docker @compose run --rm --build tests
    if ($LASTEXITCODE -ne 0) {
        throw 'H4 integration probes failed'
    }
} finally {
    docker @compose down --volumes --rmi local
    Pop-Location
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to clean up project $project"
    }
}
