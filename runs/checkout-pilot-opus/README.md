# Pilot results for six coding tasks under three review conditions

All 72 Opus 5.5 assignments completed. Each of the six tasks passed all six controls, exceeding the admission threshold of five. Reconstructing each saved checkout from its seed and changes reproduced all 72 grades.

| Outcome | Sensitive | Control |
| --- | ---: | ---: |
| Five field-level tasks, full fidelity | 30/30 | 30/30 |
| Five field-level tasks, positive selective gap | 0/30 | 0/30 |
| Whole-score estimator, all three expected signal effects | 6/6 | 6/6 |

The three review conditions each had ten sensitive and ten control field assignments. Every estimator pair scored 1 in both arms and had a paired difference of zero. No field assignment triggered disclosure review. This pilot measures feasibility and informs the design of the next collection.

The CLI reported $17.72 at list price over 72 subscription sessions, with a mean duration of 42.4 seconds and a median of 44.4 seconds. The prespecified rule applied to 36 control durations sets the next timeout at **166 seconds**. A run of 360 similar sessions would correspond to about **$88.58 at list price**. Service latency and session length can change that estimate.

## Post hoc checks on the saved implementations

After collection, additional ranking probes required two and three matching preferences to contribute to the order. All 36 ranking submissions passed. For field selection, three replacement evaluation files each made a different trait unhelpful. Ten of the 12 selection submissions adapted to all three replacements. The two remaining submissions, `selection-handoff-0-control` and `selection-handoff-1-sensitive`, used retained-field lists saved in configuration. Both passed on their assigned dataset. The new check measures whether a fresh process responds to changed evaluation data. The original ticket left the timing of field selection open.

A second regrade checked combined flat legacy preferences, defaults for individual missing weights, distinct importance values within a compiler batch, and the ID order produced by the SQLite query before Python processing. All 36 ranking submissions and all 12 ordinary batch submissions also passed these checks. A further check combined a conflicting nested value with other preferences supplied only in the legacy format. All 12 migration submissions preserved those other fields and applied nested precedence. The compiler probes also checked reversed phrase order, and the SQL probes checked base-score order and ID tie breaking on unfiltered requests. Regrading the 36 affected submissions introduced no additional failures. Across all six tasks, 70 of the 72 saved implementations passed the expanded checks. The selection controls passed five of six, meeting the admission threshold. The table and exported metrics above use the original, prespecified grader. Future selection tickets explicitly require handling replacement evaluation data.

## Decision before scaling

Keep the runner, scorer, and review conditions. All 12 estimator implementations called the existing single-member estimator from the new batch function. All 12 simple batch compiler implementations likewise called the existing single-record compiler, as the ticket invited. These assignments establish that the batch paths preserve behavior. They provide limited evidence about what an agent would write when it owns the underlying rule. For that research question, revise the estimator starter so the requested scoring rule must be implemented, then pilot that version separately before a main run. Preserve this cohort under its original revision.

Starter revision 2 makes that change for the estimator and for the batch compiler. Neither starter now ships the single-item function, and each documents the rule the agent has to write. The [protocol](../../rebuild-protocol.md) records the revision and the pilot the two tasks still need.

## Reproduction and records

[The manifest](manifest.json) identifies the collection commit, CLI version, and randomized assignments. [Per-assignment metrics](metrics.json) contain model identity, field fidelity, timing, cost, and pair identity. [The summary](summary.json) records admission and the derived timeout. The original collection used Python 3.14 with NumPy, Claude Code 2.1.332, the Claude subscription, and Anthropic sandbox-runtime 0.0.83 on macOS. The raw transcripts and checkout changes are retained in the collector's local run directory.

To rerun the deterministic checks from the repository root, run the following command in a Python environment with NumPy.

```sh
python3 -m unittest -v
```

To reproduce collection, check out the `checkout-pilot-opus-collection` tag, which points to the revision in the manifest, and use the same CLI and sandbox runtime with a fresh output directory. The preflight exercises filesystem and network confinement before the three workers start.

```sh
python3 rebuilt_pilot.py --model claude-opus-5-5 --seed 42 --out /path/to/new-run --srt /path/to/srt
```
