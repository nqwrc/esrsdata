<#
.SYNOPSIS
    The local gate: lint, format, types, the test suite, then the census
    verifier, in one command.

.DESCRIPTION
    CI (.github/workflows/ci.yml) runs lint, format, types and offline tests; the
    full local gate also runs the census verifier. This puts everything
    behind one command with one exit code, and it is still the authoritative gate.

    ruff format --check and mypy joined the gate on 2026-09-09 (#137). They were
    configured all along - pyproject sets mypy's files to src, tests and scripts
    under strict mode - but nothing ran them, and unenforced configuration only
    drifts: 52 unformatted files and 61 type errors on 2026-09-08, 60 and 70 one
    merge later. Both are enforced here so a pull request cannot widen them while
    passing the gate. mypy is invoked bare so it reads that files list rather
    than being narrowed to src on the command line.

    The census verifier is deliberately harder to satisfy than the suite, because
    it re-derives published figures. Two of its checks need things a clone does
    not have:

    * `conversion_controls` reruns Arelle, which is the optional `xbrl` extra.
      This script passes --skip-arelle-control, which trusts the archived control
      result instead. To rerun it for real: `uv sync --extra xbrl`, then run
      scripts/verify_census.py directly.
    * `manifest` compares dist/ against dist/SHA256SUMS.txt, and dist/ is
      gitignored - it is a build artifact, not tracked evidence. That FAIL is
      expected here and is allow-listed by name below.

    The allow-list is by name and not a blanket tolerance: a third failing check
    fails this script. Nothing is rebuilt to make a check pass. Running
    scripts/build_census_release.py would materialise dist/ and turn `manifest`
    green, but it would be checking a manifest against the files it was just
    generated from, which is a decoration. The published archive's hashes live in
    the Zenodo record's SHA256SUMS.txt, which is not in this tree, so whether HEAD
    still rebuilds the release byte-identically cannot be established locally.

.EXAMPLE
    pwsh -File scripts/check.ps1
#>

[CmdletBinding()]
param()

Set-StrictMode -Version Latest

# Checks that cannot pass in a plain clone, named individually so that a new
# failure is never mistaken for one of these.
$KnownLocalGaps = @('manifest')

$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'

if (-not (Test-Path -LiteralPath $python)) {
    Write-Host "no interpreter at $python"
    Write-Host "  run: uv sync"
    exit 2
}

# Assigned before the try so that a run dying inside it still reaches the
# "UNREADABLE" branch below. Under Set-StrictMode an unassigned variable is a
# terminating error, which would replace that answer with a stack trace. The
# three static results are pre-assigned for the same reason: a run that dies in
# pytest still has to be able to print what lint and types said.
$censusOutput = @()
$lintOk = $false
$formatOk = $false
$typesOk = $false

Push-Location $root
try {
    # The static checks run first and cost seconds. They do not short-circuit the
    # rest: one command should answer every question it was asked, not the first
    # one that fails.
    Write-Host 'ruff check'
    Write-Host '----------'
    & $python -m ruff check .
    $lintOk = ($LASTEXITCODE -eq 0)

    Write-Host ''
    Write-Host 'ruff format --check'
    Write-Host '-------------------'
    & $python -m ruff format --check .
    $formatOk = ($LASTEXITCODE -eq 0)

    Write-Host ''
    Write-Host 'mypy'
    Write-Host '----'
    & $python -m mypy
    $typesOk = ($LASTEXITCODE -eq 0)

    Write-Host ''
    Write-Host 'pytest'
    Write-Host '------'
    # No -q here: pyproject's addopts already carries one, and a second suppresses
    # the summary line that is the whole point of running this.
    & $python -m pytest
    $suiteOk = ($LASTEXITCODE -eq 0)

    Write-Host ''
    Write-Host 'verify_census'
    Write-Host '-------------'
    & $python scripts/verify_census.py --skip-arelle-control 2>&1 |
        Tee-Object -Variable censusOutput
}
finally {
    Pop-Location
}

# Read the verifier's own Verdict block rather than its exit code. The exit code
# says only "something failed", and this script needs to know which thing.
$verdict = @{}
$inVerdict = $false
foreach ($line in $censusOutput) {
    $text = [string]$line
    if ($text -match '^Verdict\s*$') { $inVerdict = $true; continue }
    if ($inVerdict -and $text -match '^\s+(\S+)\s+(PASS|FAIL)\s*$') {
        $verdict[$Matches[1]] = $Matches[2]
    }
}

$failed = @($verdict.Keys | Where-Object { $verdict[$_] -eq 'FAIL' } | Sort-Object)
$unexpected = @($failed | Where-Object { $KnownLocalGaps -notcontains $_ })
$gaps = @($failed | Where-Object { $KnownLocalGaps -contains $_ })

Write-Host ''
Write-Host 'check summary'
Write-Host '-------------'
Write-Host ("  ruff check               {0}" -f $(if ($lintOk) { 'PASS' } else { 'FAIL' }))
Write-Host ("  ruff format              {0}" -f $(if ($formatOk) { 'PASS' } else { 'FAIL' }))
Write-Host ("  mypy                     {0}" -f $(if ($typesOk) { 'PASS' } else { 'FAIL' }))
Write-Host ("  pytest                   {0}" -f $(if ($suiteOk) { 'PASS' } else { 'FAIL' }))

if ($verdict.Count -eq 0) {
    # A verifier that prints no verdict has changed shape, and silently reporting
    # "no failures" for it would be the worst answer available.
    Write-Host '  census verifier          UNREADABLE - no Verdict block was parsed'
    $censusOk = $false
}
else {
    $censusOk = ($unexpected.Count -eq 0)
    $note = if ($gaps.Count -gt 0) { " ({0} known local gap: {1})" -f $gaps.Count, ($gaps -join ', ') } else { '' }
    Write-Host ("  census verifier          {0}{1}" -f $(if ($censusOk) { 'PASS' } else { 'FAIL' }), $note)
    foreach ($check in $unexpected) {
        Write-Host "  unexpected failure       $check"
    }
}

if (-not $formatOk) {
    Write-Host ''
    Write-Host '  formatting drift is not a judgement call. To clear it:'
    Write-Host '    .venv\Scripts\python.exe -m ruff format .'
}

if ($gaps -contains 'manifest') {
    Write-Host ''
    Write-Host '  manifest needs dist/, which is gitignored. scripts/build_census_release.py'
    Write-Host '  writes it; the published hashes are in the Zenodo record, not in this tree.'
}

if ($lintOk -and $formatOk -and $typesOk -and $suiteOk -and $censusOk) {
    Write-Host ''
    Write-Host '  ok'
    exit 0
}

exit 1
