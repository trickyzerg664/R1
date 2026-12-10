"""Replay a teacher's first action through the pinned Search-R1 collector."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys

from search_sft.common import read_jsonl, sha256, write_json, write_jsonl


def replay(run):
    config = json.loads((run/'experiment.json').read_text())
    manifest = json.loads((run/'collect-manifest.json').read_text())
    questions = run/'questions.jsonl'
    assert sha256(questions)==manifest['question_sha256']
    if questions.stat().st_size==0:
        write_json(run/'collect/status.json',dict(phase='complete',complete=0,total=0))
        return
    pinned = Path(config['archived_driver'])
    assert sha256(pinned)==config['archived_driver_sha256']
    source = pinned.read_text()
    edits = {
        'model_label = "sft-full-step88"': 'model_label = "teacher-action-then-step88"',
        'start = group[0][\'prefix\'][\'next_turn\'] if sampling else 1':
            "start = group[0]['prefix']['next_turn']",
        '        for r,seq in zip(active,sequences[:,width:].tolist()):':
            '        for r,seq in zip(active,suffixes):',
        "            r['turns'].append(turn)":
            "            turn['actor'] = 'teacher' if number == start else 'student'\n"
            "            r['turns'].append(turn)",
        'for i in range(0,len(pending),batch_size):\n    wave_start=time.monotonic()\n'
        '    observed=evaluate(pending[i:i+batch_size])':
            "waves = []\nfor start_turn in sorted({r['prefix']['next_turn'] for r in pending}):\n"
            "    group = [r for r in pending if r['prefix']['next_turn'] == start_turn]\n"
            "    waves.extend(group[i:i+batch_size] for i in range(0, len(group), batch_size))\n"
            "for i,wave in enumerate(waves):\n    wave_start=time.monotonic()\n    observed=evaluate(wave)",
    }
    for before,after in edits.items():
        assert source.count(before)==1, before
        source = source.replace(before,after)
    head = source.index('        sequences=model.generate(')
    tail = source.index('        searching=[]',head)
    generate = source[head:tail].rstrip('\n').replace('\n','\n    ')
    source = (
        source[:head]
        + "        if number == start:\n"
        + "            suffixes = [tok.encode(r['teacher_action'], add_special_tokens=False) for r in active]\n"
        + "            assert all(0 < len(ids) <= max_new for ids in suffixes)\n"
        + "        else:\n    " + generate + "\n"
        + "            suffixes = sequences[:,width:].tolist()\n"
        + source[tail:]
    )
    saved = run/'executed-driver.py'
    program = compile(source,str(saved),'exec')
    saved.write_text(source)
    os.environ.setdefault('SFT_EVAL_BATCH','4')
    sys.argv = [str(saved),str(run)]
    exec(program,{'__file__':str(saved),'__name__':'__main__'})


def summarize(run, decisions=None):
    cases = {r['id']:r for r in read_jsonl(run/'cases.jsonl')}
    routing = list(read_jsonl(run/'routing.jsonl'))
    controls = {r['id']:r for r in read_jsonl(run/'controls.jsonl')}
    replay_file = run/'collect/trajectories.jsonl'
    results = {r['id']:r for r in read_jsonl(replay_file)} if replay_file.exists() else {}
    assert set(results) == {r['id'] for r in routing if r['status']=='ready'}, 'Replay is incomplete'
    audit = []
    for key, row in sorted(results.items()):
        original = cases[row['question_id']]
        cut = row['prefix']['next_turn']
        first = row['turns'][0]
        assert first['actor']=='teacher' and first['input_ids_before']==original['turns'][cut-1]['input_ids_before']
        assert first['generated']==row['teacher_action']
        # Store only model-visible evidence for semantic adjudication.
        def visible(t):
            return {k:t[k] for k in ('turn','actor','generated','action','value','visible_observation') if k in t}
        audit.append(dict(
            id=key, question=original['question'], question_id=row['question_id'], arm=row['arm'], cut=cut,
            reference_answers=original['golden_answers'], prefix=[visible(t) for t in original['turns'][:cut-1]],
            control_answer=controls[key]['answer'], control_turns=[visible(t) for t in controls[key]['turns']],
            corrected_answer=row['answer'], corrected_exact_match=row['strict_em'],
            corrected_turns=[visible(t) for t in row['turns']],
        ))
    write_jsonl(run/'review-queue.jsonl',audit)
    requests = list(read_jsonl(run/'requests.jsonl'))
    teacher_calls = sum(':teacher:' in r['key'] for r in requests)
    summary = dict(question_count=len(cases), replayed_arms=len(audit), teacher_calls=teacher_calls,
                   routing=dict(Counter(r['status'] for r in routing)),
                   corrected_exact_matches=sum(a['corrected_exact_match'] for a in audit),
                   semantic_review='pending')
    if decisions is not None:
        verdicts = list(read_jsonl(decisions))
        by_id = {r['id']:r for r in verdicts}
        assert len(by_id)==len(verdicts) and by_id.keys()=={r['id'] for r in audit}
        selected = {}
        comparisons = []
        for item in audit:
            verdict = by_id[item['id']]
            fields = ('action_effective','grounded_recovery','control_grounded')
            assert all(type(verdict.get(k)) is bool for k in fields)
            assert verdict['reason'].strip()
            assert not verdict['grounded_recovery'] or item['corrected_answer']
            assert not verdict['control_grounded'] or item['control_answer']
            if verdict['action_effective'] or verdict['grounded_recovery']:
                assert verdict['evidence'] and all(isinstance(q,str) and q.strip() for q in verdict['evidence'])
                observations = [t.get('visible_observation','') for t in item['prefix'] + item['corrected_turns']]
                assert all(any(q in t for t in observations) for q in verdict['evidence'])
            if verdict['action_effective']:
                first = item['corrected_turns'][0]
                immediate = ([first.get('visible_observation','')] if first['action']=='search' else
                             [t.get('visible_observation','') for t in item['prefix']])
                assert any(q in text for q in verdict['evidence'] for text in immediate), item['id']
            comparisons.append(dict(arm=item['arm'], **{k:verdict[k] for k in fields}))
            if verdict['action_effective']:
                qid = item['question_id']
                prior = selected.get(qid)
                if prior is not None and (prior['grounded_recovery'],prior['arm']=='diagnosed') >= (
                        verdict['grounded_recovery'],item['arm']=='diagnosed'):
                    continue
                first = results[item['id']]['turns'][0]
                selected[qid] = dict(question_id=qid,arm=item['arm'],grounded_recovery=verdict['grounded_recovery'],
                                     input_ids=first['input_ids_before']+first['generated_ids'],
                                     target_length=len(first['generated_ids']),decision=verdict)
        summary.update(semantic_review='complete',unique_training_questions=len(selected),
                       effective_unique_questions_per_100_teacher_calls=(
                           100*len(selected)/teacher_calls if teacher_calls else None),
                       effective_arms=sum(r['action_effective'] for r in comparisons),
                       gained_grounded=sum(r['grounded_recovery'] and not r['control_grounded'] for r in comparisons),
                       lost_grounded=sum(not r['grounded_recovery'] and r['control_grounded'] for r in comparisons),
                       by_arm={
                           arm:{'reviewed':len(rows), **{k:sum(r[k] for r in rows) for k in (
                               'action_effective','grounded_recovery','control_grounded')}}
                           for arm in ('diagnosed','old')
                           for rows in [[r for r in comparisons if r['arm']==arm]]
                       })
        write_jsonl(run/'semantic-decisions.jsonl',verdicts)
        write_jsonl(run/'training-actions.jsonl',selected.values())
    write_json(run/'pilot-summary.json',summary)
    print(json.dumps(summary))


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('stage',choices=['replay','summarize'])
    parser.add_argument('run',type=Path)
    parser.add_argument('--decisions',type=Path)
    args = parser.parse_args()
    if args.stage=='replay':
        replay(args.run)
    else:
        summarize(args.run,args.decisions)
