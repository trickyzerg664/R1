"""References to frozen trajectories and storage for exact visible search results."""
import hashlib
import json
from pathlib import Path
import sqlite3

from search_sft.common import read_jsonl, sha256


SCHEMA = 2


def trajectory_rows(path):
    with path.open('rb') as stream:
        offset = stream.tell()
        while line := stream.readline():
            yield offset, line, json.loads(line)
            offset = stream.tell()


def source_reference(path, offset, line):
    return dict(source_file=str(path), source_offset=offset, source_size=len(line),
                source_row_sha256=hashlib.sha256(line).hexdigest())


def original_case(ref):
    if 'source_file' not in ref:
        return ref
    with Path(ref['source_file']).open('rb') as stream:
        stream.seek(ref['source_offset'])
        line = stream.read(ref['source_size'])
    if hashlib.sha256(line).hexdigest() != ref['source_row_sha256']:
        raise ValueError(f"Frozen source row changed: {ref['id']}")
    source = json.loads(line)
    assert source['id']==ref['id']
    original = dict(ref, question=source['question'], golden_answers=source['golden_answers'],
                    original_answer=source['answer'], original_stop=source['stop_reason'])
    original['turns'] = source['turns']
    return original


def load_run(run):
    config = json.loads((run/'experiment.json').read_text())
    assert config['cases_sha256']==sha256(run/'cases.jsonl')
    return config, {ref['id']:original_case(ref) for ref in read_jsonl(run/'cases.jsonl')}


def replay_input(row, turn, arm, action):
    before = row['turns'][:turn-1]
    searches = [t for t in before if t.get('retrieved') or t.get('retrieved_ids')]
    return dict(id=f"{row['id']}::{arm}", question_id=row['id'], source=row['source'],
                question=row['question'], golden_answers=row['golden_answers'], arm=arm,
                prefix=dict(input_ids=row['turns'][turn-1]['input_ids_before'], next_turn=turn,
                            queries=[t['value'] for t in searches],
                            observation_ids=[t.get('retrieved_ids') or [d['id'] for d in t['retrieved']]
                                             for t in searches]), teacher_action=action)


def hydrate_question(row, cases, responses):
    if 'teacher_request' not in row:
        return row
    result = replay_input(cases[row['question_id']],row['turn'],row['arm'],
                          responses[row['teacher_request']]['content'].strip())
    assert row['id']==result['id']
    return result


def token_digest(ids):
    return hashlib.sha256(json.dumps(ids,separators=(',',':')).encode()).hexdigest()


class ReplayArchive:
    """Save each exact model-visible observation once, before its trace refers to it."""

    def __init__(self, run, writable=False):
        path = (run/'visible-evidence.sqlite3').resolve()
        self.connection = (sqlite3.connect(path) if writable else
                           sqlite3.connect(path.as_uri()+'?mode=ro',uri=True))
        if writable:
            self.connection.execute('CREATE TABLE IF NOT EXISTS evidence (id TEXT PRIMARY KEY, visible TEXT NOT NULL)')

    def close(self):
        self.connection.close()

    def save_trace(self, source):
        trace = {k:v for k,v in source.items() if k not in ('prefix','question','golden_answers','teacher_action','turns')}
        trace['turns'] = []
        with self.connection:
            for original in source['turns']:
                turn = {k:v for k,v in original.items() if k not in (
                    'input_ids_before','prefix_input_ids','generated_ids','observation_ids',
                    'visible_observation','retrieved')}
                if original.get('actor')=='teacher':
                    turn['input_sha256'] = token_digest(original['input_ids_before'])
                    turn['generated_ids'] = original['generated_ids']
                if 'visible_observation' in original:
                    text = original['visible_observation']
                    ref = hashlib.sha256(text.encode()).hexdigest()
                    self.connection.execute('INSERT OR IGNORE INTO evidence VALUES (?,?)',(ref,text))
                    turn['evidence_id'] = ref
                    turn['retrieved_ids'] = [doc['id'] for doc in original['retrieved']]
                trace['turns'].append(turn)
        return trace

    def for_review(self, turn):
        result = {k:v for k,v in turn.items() if k in (
            'turn','actor','generated','action','value','visible_observation','evidence_id')}
        if 'evidence_id' in turn:
            row = self.connection.execute('SELECT visible FROM evidence WHERE id=?',(turn['evidence_id'],)).fetchone()
            if row is None:
                raise ValueError(f"Replay evidence is missing: {turn['evidence_id']}")
            result['visible_observation'] = row[0]
        return result
