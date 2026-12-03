"""Point-in-time file ingestion and on-demand finance and weather observations."""

import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import io
import json
import math
from itertools import islice
from pathlib import Path
import re
from types import MappingProxyType
from urllib import request, parse
from xml.etree import ElementTree

from utils.network import open_url, run_http

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MAX_FEED_BYTES = 16 * 1024 * 1024
MAX_ROWS = 10000
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def timestamp(value):
    """Canonical UTC text and integer microseconds; never accept a naive clock."""
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError('An ISO-8601 timestamp with timezone is required')
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Timestamps must include a timezone')
    parsed = parsed.astimezone(timezone.utc)
    delta = parsed - _EPOCH
    micros = (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds
    return parsed.isoformat(timespec='microseconds').replace('+00:00', 'Z'), micros


def project_path(path):
    candidate = Path(path)
    candidate = (PROJECT_ROOT / candidate if not candidate.is_absolute() else candidate).resolve()
    if not candidate.is_relative_to(PROJECT_ROOT):
        raise ValueError('Path must stay inside the Maximus project')
    return candidate


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON field')
        result[key] = value
    return result


def _cell(value):
    if value is not None and type(value) not in (str, bool, int, float):
        raise ValueError('Feed values must be scalar JSON values')
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            finite = math.isfinite(value)
        except OverflowError:
            finite = False
        if not finite:
            raise ValueError('Non-finite or oversized numeric data is not supported')
    if len(canonical(value).encode('utf-8')) > 2048:
        raise ValueError('Feed cell exceeds the size limit')
    return value


def normalize_observations(data=None, *, source_path=None, provider=None, as_of, received_at):
    """Small operational datasets; targets and future/private rows never enter a brief.

    Live inputs use receipt time unless the producer explicitly supplies availability.
    This adapter does not reinterpret unknown timestamps as historical knowledge.
    """
    source = 'inline'
    if source_path is not None:
        path = project_path(source_path)
        if path.suffix.lower() not in ('.csv', '.json') or not path.is_file():
            raise ValueError('Select a project-local CSV or JSON file')
        with path.open('rb') as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise ValueError('Interactive datasets are limited to 64 KiB')
        data, source = raw.decode('utf-8-sig'), str(path.relative_to(PROJECT_ROOT))
    if provider is not None:
        if not isinstance(provider, dict) or set(provider) - {'feed', 'currency', 'latitude', 'longitude'}:
            raise ValueError('Invalid provider request')
        try:
            observation = DataIngestionEngine().pull(**provider)
        except (csv.Error, ElementTree.ParseError, KeyError, TypeError, OverflowError) as error:
            raise ValueError('The provider did not return valid observations') from error
        data = [dict(entity=observation.entity, value=observation.value, unit=observation.unit,
                     timestamp=observation.observed_at, available_at=observation.available_at)]
        source = observation.source
        # A provider response cannot be visible before it actually arrived.
        if as_of == received_at:
            as_of = observation.available_at
    if isinstance(data, str):
        if len(data.encode()) > 65536:
            raise ValueError('Interactive datasets are limited to 64 KiB')
        if data.lstrip().startswith(('{', '[')):
            data = json.loads(data, object_pairs_hook=_unique_object)
        else:
            reader = csv.DictReader(io.StringIO(data), strict=True)
            if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
                raise ValueError('CSV headers must be unique')
            rows = []
            try:
                parsed_rows = list(islice(reader, 129))
            except csv.Error as error:
                raise ValueError('Malformed CSV data') from error
            for row in parsed_rows:
                if None in row or any(value is None for value in row.values()):
                    raise ValueError('Malformed CSV row')
                for key, value in row.items():
                    try:
                        row[key] = json.loads(value)
                    except ValueError:
                        pass
                rows.append(row)
                if len(rows) > 128:
                    raise ValueError('Interactive datasets are limited to 128 rows')
            data = rows
    if isinstance(data, dict):
        data = data.get('records', [data])
    if not isinstance(data, list) or not 1 <= len(data) <= 128 or len(canonical(data).encode()) > 65536:
        raise ValueError('Supply 1–128 rows within 64 KiB')
    cutoff = timestamp(as_of)[1]
    clean, withheld = [], 0
    reserved = {'timestamp', 'observed_at', 'available_at', 'actual', 'outcome', 'target',
                'outcome_timestamp', 'private', 'personal', 'scope'}
    for row in data:
        if not isinstance(row, dict) or not 1 <= len(row) <= 64:
            raise ValueError('Rows must be objects with at most 64 fields')
        # Apply identical normalization to visibility checks and target removal.
        row = _unique_object([(key.strip().casefold() if isinstance(key, str) and
                              key.strip().casefold() in reserved else key, value) for key, value in row.items()])
        observed, observed_us = timestamp(row.get('timestamp', row.get('observed_at', received_at)))
        available, available_us = timestamp(row.get('available_at', observed))
        if available_us < observed_us:
            raise ValueError('Availability cannot precede the observation')
        if max(observed_us, available_us) > cutoff or row.get('private') or row.get('personal') or row.get('scope') in ('personal', 'private'):
            withheld += 1
            continue
        fields = {}
        for key, value in row.items():
            if not isinstance(key, str) or not 1 <= len(key) <= 64:
                raise ValueError('Invalid observation field')
            if key.strip().casefold() not in reserved:
                fields[key] = _cell(value)
        if not fields:
            raise ValueError('An observation requires non-target data')
        if len(canonical(fields).encode()) > 7000:
            raise ValueError('Observation exceeds the graph context budget')
        clean.append(dict(fields, timestamp=observed, available_at=available))
    clean.sort(key=lambda row: (row['timestamp'], row['available_at'], canonical(row)))
    if not clean:
        raise ValueError('No public observations are available at the requested cutoff')
    return clean, {'source': source, 'records': len(clean), 'withheld_records': withheld, 'cutoff': as_of}


@dataclass(frozen=True)
class HistoricalRecord:
    timestamp: str
    time_us: int
    features: object
    actual: object
    outcome_timestamp: str
    outcome_us: int


@dataclass(frozen=True)
class FeedObservation:
    entity: str
    value: float
    unit: str
    source: str
    observed_at: str
    available_at: str

    def store(self, graph):
        graph.upsert_node(self.entity, {'value': self.value, 'unit': self.unit, 'source': self.source},
                          observed_at=self.observed_at, available_at=self.available_at)


class DataIngestionEngine:
    def pull(self, feed, *, currency='USD', latitude=None, longitude=None, opener=None, clock=None):
        """Read one ECB daily reference rate or Open-Meteo current temperature.

        A provider observation first becomes available when its complete response
        has been received. The ECB observation date denotes a daily reference period.
        """
        if feed == 'finance' and isinstance(currency, str) and re.fullmatch('[A-Z]{3}', currency):
            url = 'https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml'
        elif feed == 'weather' and all(type(n) in (int, float) and math.isfinite(n)
                and -bound <= n <= bound for n, bound in ((latitude, 90), (longitude, 180))):
            query = parse.urlencode({'latitude':latitude, 'longitude':longitude,
                                     'current':'temperature_2m', 'timezone':'GMT', 'timeformat':'unixtime'})
            url = 'https://api.open-meteo.com/v1/forecast?' + query
        else:
            raise ValueError('Select a valid finance currency or weather coordinates')

        def receive():
            with open_url(opener or request.urlopen, request.Request(url), timeout=5) as response:
                body = response.read(262145)
            if len(body) > 262144:
                raise ValueError('Feed response exceeds 256 KiB')
            return body

        body = run_http(receive, timeout=5)
        available, available_us = timestamp((clock or (lambda: datetime.now(timezone.utc).isoformat()))())
        if feed == 'finance':
            root = ElementTree.fromstring(body)
            day = root.find('.//{*}Cube[@time]')
            rate = day.find(f'{{*}}Cube[@currency="{currency}"]') if day is not None else None
            if rate is None:
                raise ValueError('Currency missing from ECB feed')
            observed, observed_us = timestamp(day.attrib['time'] + 'T00:00:00Z')
            value, unit, entity = float(rate.attrib['rate']), currency + '/EUR', 'fx:EUR:' + currency
            if value <= 0:
                raise ValueError('Invalid exchange rate')
        else:
            data = json.loads(body, object_pairs_hook=_unique_object)
            value, instant = data['current']['temperature_2m'], data['current']['time']
            if (type(instant) is not int or type(value) not in (float, int)
                    or data['current_units']['temperature_2m'] != '°C'):
                raise ValueError('Invalid weather observation')
            observed, observed_us = timestamp(datetime.fromtimestamp(instant, timezone.utc).isoformat())
            unit, entity = '°C', f'weather:{float(latitude)}:{float(longitude)}'
        if not math.isfinite(value) or observed_us > available_us:
            raise ValueError('Invalid value or future observation')
        return FeedObservation(entity, value, unit, url, observed, available)

    def push(self, source, **columns):
        """Ingest a local CSV or JSON using the same point-in-time replay contract."""
        return self.load(source, **columns)

    def load(self, source, *, feature_columns, timestamp_column='timestamp',
             outcome_column='actual', outcome_timestamp_column='outcome_timestamp'):
        """Only explicit feature columns become observations; targets stay separate.

        `timestamp` means information available at the prediction decision, and
        `outcome_timestamp` must be strictly later. Producers must stamp availability
        honestly; values are never normalized or fitted using the full dataset.
        """
        if isinstance(feature_columns, str):
            raise ValueError('Feature columns must be a sequence of column names')
        features = tuple(feature_columns)
        reserved = (timestamp_column, outcome_column, outcome_timestamp_column)
        if (not 1 <= len(features) <= 64 or len(set(features)) != len(features)
                or len(set(reserved)) != 3 or set(features).intersection(reserved)
                or any(not isinstance(name, str) or not name or len(name) > 64
                       for name in (*features, *reserved))):
            raise ValueError('Select distinct feature columns, excluding time and target fields')
        source = project_path(source)
        with source.open('rb') as stream:
            content = stream.read(MAX_FEED_BYTES + 1)
        return self.parse(content, suffix=source.suffix, feature_columns=features,
                          timestamp_column=timestamp_column, outcome_column=outcome_column,
                          outcome_timestamp_column=outcome_timestamp_column)

    def parse(self, content, *, suffix, feature_columns, timestamp_column='timestamp',
              outcome_column='actual', outcome_timestamp_column='outcome_timestamp', require_order=False):
        """Validate in-memory CSV/JSON bytes with exactly the load() schema.

        With `require_order`, rows must already be strictly increasing by decision time
        in file order; they are never sorted, filled or dropped to make them pass.
        """
        if isinstance(feature_columns, str):
            raise ValueError('Feature columns must be a sequence of column names')
        features = tuple(feature_columns)
        reserved = (timestamp_column, outcome_column, outcome_timestamp_column)
        if (not 1 <= len(features) <= 64 or len(set(features)) != len(features)
                or len(set(reserved)) != 3 or set(features).intersection(reserved)
                or any(not isinstance(name, str) or not name or len(name) > 64
                       for name in (*features, *reserved))):
            raise ValueError('Select distinct feature columns, excluding time and target fields')
        if not isinstance(content, (bytes, bytearray)) or len(content) > MAX_FEED_BYTES:
            raise ValueError('Feed exceeds 16 MiB')
        suffix = str(suffix).lower()
        text = bytes(content).decode('utf-8-sig')
        if suffix == '.csv':
            reader = csv.DictReader(io.StringIO(text), strict=True)
            if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
                raise ValueError('CSV headers must be unique')
            rows = []
            for row in reader:
                if None in row or any(value is None for value in row.values()):
                    raise ValueError('Malformed CSV row')
                for key, value in row.items():
                    if key in reserved[:1] or key == outcome_timestamp_column:
                        continue
                    try:
                        row[key] = json.loads(value) if value else None
                    except ValueError:
                        pass
                rows.append(row)
                if len(rows) > MAX_ROWS:
                    raise ValueError('Feed exceeds the row limit')
        elif suffix == '.json':
            rows = json.loads(text, object_pairs_hook=_unique_object)
            if isinstance(rows, dict):
                rows = rows.get('records')
        else:
            raise ValueError('Only CSV and JSON feeds are supported')
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
            raise ValueError('Feed must contain 1–10000 records')
        records = []
        for row in rows:
            if not isinstance(row, dict) or any(name not in row for name in (*features, *reserved)):
                raise ValueError('Feed row is missing required fields')
            now, now_us = timestamp(row[timestamp_column])
            outcome, outcome_us = timestamp(row[outcome_timestamp_column])
            if outcome_us <= now_us:
                raise ValueError('Outcomes must become available strictly after their decision tick')
            records.append(HistoricalRecord(now, now_us,
                MappingProxyType({name: _cell(row[name]) for name in features}),
                _cell(row[outcome_column]), outcome, outcome_us))
        if require_order:
            for index, (a, b) in enumerate(zip(records, records[1:]), start=2):
                if b.time_us <= a.time_us:
                    raise ValueError(f'Row {index} decision timestamp {b.timestamp} is not strictly later than '
                                     f'the previous row ({a.timestamp}); supply rows in increasing time order '
                                     'without duplicates')
        records.sort(key=lambda row: row.time_us)
        if any(a.time_us == b.time_us for a, b in zip(records, records[1:])):
            raise ValueError('Duplicate decision timestamps are ambiguous')
        return tuple(records)
