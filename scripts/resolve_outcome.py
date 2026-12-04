#!/usr/bin/env python
"""Resolve a live decision with an explicit, locally supplied outcome, or inspect where a decision stands.

    resolve_outcome.py resolve REPLAY_ID --metric price --value 104.2 --observed-at 2026-03-01T12:00:00Z \
        --available-at 2026-03-01T12:05:00Z --source close-feed [--unit USD] [--evidence-sha256 HEX]
    resolve_outcome.py status REPLAY_ID

The outcome is scored only against the forecast target the decision froze when it was made; nothing is inferred
from consensus. Output is one line of JSON with no raw payloads. Exit status: 0 recorded/duplicate/status,
2 invalid or ineligible request, 3 conflicting outcome, 1 unexpected failure. ``--ledger`` and ``--credibility``
point at relocated stores (inside the project); a refused request never creates the credibility store.
"""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.credibility import CREDIBILITY_PATH, ResolutionConflict, ResolutionError
from core.outcomes import LEDGER_PATH, replay_status, resolve_outcome


def _parser():
    parser = argparse.ArgumentParser(prog='resolve_outcome', description=__doc__.split('\n\n')[0])
    parser.add_argument('--ledger', default=str(LEDGER_PATH), help='live replay ledger (default: the installed one)')
    parser.add_argument('--credibility', default=str(CREDIBILITY_PATH), help='credibility store (default: the installed one)')
    commands = parser.add_subparsers(dest='command', required=True)
    resolve = commands.add_parser('resolve', help='record one outcome for one decision')
    resolve.add_argument('replay_id')
    resolve.add_argument('--metric', required=True)
    resolve.add_argument('--value', required=True, type=float)
    resolve.add_argument('--observed-at', required=True, help='when the value was observed, ISO-8601 with timezone')
    resolve.add_argument('--available-at', required=True, help='when it became knowable, ISO-8601 with timezone')
    resolve.add_argument('--source', required=True, help='short label for where the outcome came from (not a path or URL)')
    resolve.add_argument('--unit')
    resolve.add_argument('--evidence-sha256')
    status = commands.add_parser('status', help='show whether a decision is resolved, unresolved or unscorable')
    status.add_argument('replay_id')
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        if args.command == 'status':
            answer = replay_status(args.replay_id, ledger_path=args.ledger, credibility_path=args.credibility)
        else:
            outcome = {'value': args.value, 'metric': args.metric, 'observed_at': args.observed_at,
                       'available_at': args.available_at, 'source': args.source}
            for name in ('unit', 'evidence_sha256'):
                if getattr(args, name) is not None:
                    outcome[name] = getattr(args, name)
            answer = resolve_outcome(args.replay_id, outcome, ledger_path=args.ledger, credibility_path=args.credibility)
        print(json.dumps(answer, sort_keys=True, allow_nan=False))
        return 0
    except ResolutionConflict as error:
        print(json.dumps({'status': 'conflict', 'code': error.code, 'error': str(error)}, sort_keys=True))
        return 3
    except ResolutionError as error:
        print(json.dumps({'status': 'rejected', 'code': error.code, 'error': str(error)}, sort_keys=True))
        return 2
    except (ValueError, LookupError) as error:
        print(json.dumps({'status': 'rejected', 'code': 'invalid', 'error': str(error)[:200]}, sort_keys=True))
        return 2
    except Exception as error:   # never a traceback with paths on the operator's terminal
        print(json.dumps({'status': 'error', 'code': 'unexpected', 'error': type(error).__name__}, sort_keys=True))
        return 1


if __name__ == '__main__':
    sys.exit(main())
