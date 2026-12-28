# Calibration receipt (synthetic)

225 investigations of faults we wrote ourselves, in rules mode, on 25 December 2026. **This is not accuracy on real incidents.** Run it again with `python benchmarks/calibration.py`.

## Taking evidence away

| Evidence Cairn could read | Cases | Coverage | Mean confidence | Answered | Of those, right | INCONCLUSIVE |
|---|---|---|---|---|---|---|
| All sources | 50 | 100% | 83% | 50 | 50 | 0 |
| No commits or schemas | 50 | 75% | 61% | 45 | 45 | 5 |
| No logs | 50 | 88% | 41% | 20 | 20 | 30 |
| No logs, runs or data checks | 50 | 62% | 25% | 0 | - | 50 |
| Alert on a service nobody connected | 25 | 100% | 0% | 0 | - | 25 |

## Stated confidence against the truth

Known faults only. An INCONCLUSIVE package still shows its best guess, so it can name the right cause without claiming it.

| Stated confidence | Cases | Named the right cause | Status given |
|---|---|---|---|
| 80 to 100% | 32 | 32 (100%) | 32 DIAGNOSED |
| 65 to 79% | 55 | 55 (100%) | 55 DIAGNOSED |
| 50 to 64% | 28 | 28 (100%) | 28 DIAGNOSED |
| below 50% | 85 | 0 (0%) | 85 INCONCLUSIVE |

## Wrong answers

None in this set.

## What the first runs found

- With every text source down, the investigation crashed. It now returns INCONCLUSIVE. Test: `test_15`.
- Without schemas and commits, 4 of 4 schema faults (seeds 900 to 903) were blamed on the service that showed the error, at 65%. Cairn now abstains there. Test: `test_16`. The table above uses other seeds.
