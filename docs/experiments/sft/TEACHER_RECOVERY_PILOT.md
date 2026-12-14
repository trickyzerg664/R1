# Teacher recovery pilot on host5

The 32-question cohort uses frozen step-88 traces from all four batches of the official 10k run. It has eight questions per NQ and HotpotQA stratum for each of repeated-search and other answered failures. Previously used training and diagnostic questions and near duplicates are filtered. Strict answer mismatch is a selection signal. Localization may abstain after examining an equivalent grounded answer.

## Run from the experiment worktree

```bash
python=/root/myprojects/R1/R1/.envs/retriever/bin/python
run=/root/data/search-r1/sft-runs/teacher-recovery-pilot-20261214-v2
export PYTHONPATH="$PWD"
export PYTHONDONTWRITEBYTECODE=1

# The cohort and estimate already exist for this run.
"$python" -m search_sft.teacher_recovery estimate "$run"

# Supply TEACHER_BASE_URL and TEACHER_MODEL for the provider.
# Load TEACHER_API_KEY from the local credential environment when required.
"$python" -m search_sft.teacher_recovery request "$run"
"$python" -m search_sft.teacher_recovery_replay replay "$run"
"$python" -m search_sft.teacher_recovery_replay summarize "$run"
```

For a new run, call `search_sft.teacher_recovery prepare RUN` first. Prepare and request both accept `--smoke` for a separate fixture-only run with no network calls. Smoke outputs test the implementation.

The locator has one call per question and can abstain. It selects a replacement action such as `A2` and references the question `Q` or earlier model-visible retrieval such as `R1`. Evidence returned by the selected action is unavailable at the replacement point. The teacher receives only the question and history before the selected action. Identical observations are sent once with chronological references. Reference answers, locator reasoning, and the rejected action are omitted from the teacher request.

The teacher has one call per valid cut, with an additional legacy cut on the repeat stratum. Requests to equal cuts are reused. The cap is 32 locator calls and 48 teacher actions. The request log records provider usage and allows completed requests to be reused after interruption. An API provider or prompt change requires a separate run.

The archived greedy student suffix at the matching cut is the control. The corrected first action uses the same saved input IDs, token limit and Wiki18 retrieval environment as that control. A teacher search uses one action slot and is followed by the same step-88 student. The frozen original driver is hashed, and the executed adaptation is saved in the output directory. Ranked search proofs use the actual visible excerpts.

The v2 case manifest stores source offsets and row hashes. The original prefix and student control are read from the archived trajectory on demand. The replay retains action and result metadata, the exact teacher target tokens, and references to exact visible observations stored once in a run-level SQLite database. Model files and the Wiki18 index are shared with the archived runner. The v1 run remains readable with the review command.

## Semantic review

The replay summary labels raw exact matches as preliminary. In v2, `review-queue.jsonl` is a metadata index. Stream the assembled review records on demand:

```bash
"$python" -m search_sft.teacher_recovery_replay review "$run"
```

Review the original visible prefix and each branch's visible retrieval. Provide one verdict per replayed arm, with unique `id`, boolean `action_effective`, `grounded_recovery`, and `control_grounded`, a short `reason`, and `evidence` as a list of verbatim quotations supporting any positive action or recovery verdict.

```bash
"$python" -m search_sft.teacher_recovery_replay summarize "$run" --decisions "$run/reviewed.jsonl"
```

This writes accepted teacher actions to `training-actions.jsonl`. Each row stores the exact original prefix followed by the teacher target and the target length. The selection prefers complete grounded recovery, then the diagnosed cut, and saves at most one supervision target per question.
