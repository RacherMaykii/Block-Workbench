"""Local writeback evidence: paths and hashes, never world file contents."""
from __future__ import annotations

import json
from pathlib import Path
from datetime import datetime, timezone
import uuid


class WritebackLog:
    def __init__(self, api, baseline_id):
        self.path = Path(api.data_root) / 'diagnostics' / ('writeback-' + uuid.uuid4().hex + '.json')
        self.data = {'schema': 'writeback-diagnostic/v1', 'baseline_id': baseline_id,
                     'started_at': datetime.now(timezone.utc).isoformat(), 'checks': [], 'status': 'started'}
        self.saved = False

    def context(self, session):
        self.data.update(original_path=str(session.info.original_path), working_path=str(session.info.world_path))
        self.save()

    def compare(self, label, path, expected, actual):
        before = {row['path']: row for row in expected}
        after = {row['path']: row for row in actual}
        differences = [{'path': name, 'expected': before.get(name), 'actual': after.get(name)}
                       for name in sorted(before.keys() | after.keys()) if before.get(name) != after.get(name)]
        self.data['checks'].append({'stage': label, 'path': str(path), 'matches': expected == actual,
                                    'expected_count': len(expected), 'actual_count': len(actual),
                                    'order_only': not differences and expected != actual,
                                    'differences': differences})
        self.save()
        return expected == actual

    def finish(self, status, **details):
        self.data.update(status=status, finished_at=datetime.now(timezone.utc).isoformat(), **details)
        self.save()

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix('.tmp')
            temporary.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding='utf8')
            temporary.replace(self.path)
            self.saved = True
        except (OSError, TypeError, ValueError):
            self.saved = False
