"""Validated, immutable industry configurations; loading never executes code."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re

from core.ingestion import PROJECT_ROOT, canonical, project_path, _unique_object

PACK_ROOT = PROJECT_ROOT / 'data' / 'personas'
PACK_NAMES = ('finance', 'defense', 'supply_chain')
MAX_PACK_BYTES = 256 * 1024


def _text(value, limit):
    return isinstance(value, str) and 0 < len(value.strip()) <= limit and not any(ord(c) < 32 for c in value)


@dataclass(frozen=True)
class Persona:
    id: str
    role: str
    role_label: str
    mandate: str
    focus: str
    regression_strategy: str
    classification_strategy: str
    window: int
    confidence: float


@dataclass(frozen=True)
class SwarmPack:
    id: str
    name: str
    description: str
    instructions: str
    sha256: str
    agents: tuple[Persona, ...]

    def metadata(self):
        counts = {}
        for agent in self.agents:
            counts[agent.role_label] = counts.get(agent.role_label, 0) + 1
        return {'id': self.id, 'name': self.name, 'sha256': self.sha256, 'roles': counts}


def load_pack(name):
    """Load a fresh snapshot of one shipped pack by ID, filename or exact local path."""
    root = project_path(PACK_ROOT)
    if not isinstance(name, (str, Path)):
        raise ValueError('Select finance, defense or supply_chain')
    supplied = str(name)
    filenames = {pack + '_pack.json': pack for pack in PACK_NAMES}
    if supplied in PACK_NAMES:
        candidate = root / (supplied + '_pack.json')
    elif supplied in filenames:
        candidate = root / supplied
    else:
        candidate = Path(name)
        if not candidate.is_absolute():
            candidate = PROJECT_ROOT / candidate
    if candidate.is_symlink():
        raise ValueError('Persona templates must not be symlinks')
    path = project_path(candidate)
    if path.parent != root or path.name not in filenames:
        raise ValueError('Only the three project-local industry templates are supported')
    return _read(path, filenames[path.name])


def available_packs():
    """Every valid pack in the packs folder, shipped ones first. A file without 256 valid personas is left out.

    Only the search-bar dropdown uses this. ``load_pack`` and the existing panels keep to the three shipped packs.
    """
    root, packs = project_path(PACK_ROOT), []
    for path in sorted(root.glob('*_pack.json')):
        pack_id = path.name.removesuffix('_pack.json')
        if path.is_symlink() or not re.fullmatch('[a-z][a-z0-9_]{0,31}', pack_id):
            continue
        try:
            packs.append(_read(path, pack_id))
        except (OSError, ValueError):
            continue
    return sorted(packs, key=lambda pack: (PACK_NAMES.index(pack.id) if pack.id in PACK_NAMES else len(PACK_NAMES), pack.id))


def catalog():
    return {'packs': [{'id': pack.id, 'label': pack.id.replace('_', ' ').capitalize(), 'name': pack.name,
                       'personas': len(pack.agents)} for pack in available_packs()]}


def _read(path, pack_id):
    with path.open('rb') as stream:
        raw = stream.read(MAX_PACK_BYTES + 1)
    if len(raw) > MAX_PACK_BYTES:
        raise ValueError('Persona template exceeds 256 KiB')
    try:
        payload = json.loads(raw, object_pairs_hook=_unique_object)
    except (ValueError, UnicodeError, RecursionError) as error:
        raise ValueError('Invalid persona JSON') from error
    if (not isinstance(payload, dict) or set(payload) !=
            {'schema_version', 'id', 'name', 'description', 'instructions', 'roles', 'agents'}
            or type(payload['schema_version']) is not int or payload['schema_version'] != 1
            or payload['id'] != pack_id
            or not _text(payload['name'], 80) or not _text(payload['description'], 600)
            or not _text(payload['instructions'], 1200)):
        raise ValueError('Invalid persona template metadata')
    roles = payload['roles']
    if not isinstance(roles, list) or not 1 <= len(roles) <= 8:
        raise ValueError('Invalid persona roles')
    lookup = {}
    for role in roles:
        if (not isinstance(role, dict) or set(role) != {'id', 'label', 'mandate'}
                or not _text(role['id'], 32) or not re.fullmatch('[a-z][a-z0-9_]*', role['id'])
                or role['id'] in lookup or not _text(role['label'], 80) or not _text(role['mandate'], 800)):
            raise ValueError('Invalid or duplicate persona role')
        lookup[role['id']] = role
    rows = payload['agents']
    if not isinstance(rows, list) or len(rows) != 256:
        raise ValueError('An industry pack must define exactly 256 agents')
    agents, identities = [], set()
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {'id', 'role', 'focus', 'replay'}
                or not _text(row['id'], 64) or not re.fullmatch('[a-z][a-z0-9_-]*', row['id'])
                or row['id'] in identities or not isinstance(row['role'], str) or row['role'] not in lookup
                or not _text(row['focus'], 256)):
            raise ValueError('Invalid or duplicate agent definition')
        replay = row['replay']
        if (not isinstance(replay, dict) or set(replay) !=
                {'regression_strategy', 'classification_strategy', 'window', 'confidence'}
                or replay['regression_strategy'] not in ('last', 'mean', 'trend')
                or replay['classification_strategy'] not in ('last', 'majority')
                or type(replay['window']) is not int or not 1 <= replay['window'] <= 128
                or type(replay['confidence']) not in (int, float) or not 0 <= replay['confidence'] <= 1):
            raise ValueError('Invalid reference predictor configuration')
        role = lookup[row['role']]
        agents.append(Persona(row['id'], row['role'], role['label'], role['mandate'], row['focus'], **replay))
        identities.add(row['id'])
    if set(lookup) != {agent.role for agent in agents}:
        raise ValueError('Every configured role must have agents')
    return SwarmPack(payload['id'], payload['name'], payload['description'], payload['instructions'],
                     hashlib.sha256(canonical(payload).encode()).hexdigest(), tuple(agents))
