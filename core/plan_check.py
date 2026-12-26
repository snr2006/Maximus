"""Checks every number in a suggested plan against the user's data and the calculated facts. Plain code, never the model.

A number is compared by what the sentence says it is, not only by its value: "in 3 days" is wrong when the stock lasts 21 days,
although "3 days before the delivery" is a fact. For each number one of four things happens:

* it says the same as the data or a fact: nothing is shown (and nothing calls it correct);
* the sentence plainly says something the data contradicts: ``wrong``, with the correct fact;
* the value is nowhere in the data or the facts: ``unknown``;
* the value is there, but the meaning is not certain: ``unchecked``.

The meaning is read with the fixed patterns below. A target ("raise the buffer to 21 days"), a condition ("if the delay is 12
days") or a negative ("will not last 24 days") is never called wrong. The plan's words are not changed: the result repeats them in
pieces, one per sentence, with the notes beside them. ``core.pack_runs.shown`` adds it each time a plan is shown, so a plan that was
saved before this existed is checked too, and its saved bytes stay as they are.
"""
from collections import namedtuple
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import logging
import re

from core.calculator import MIXED, NAMES, calculate, show
from core.plain_words import label, phrase

LOG = logging.getLogger(__name__)
WRONG, UNKNOWN, UNSURE = 'wrong', 'unknown', 'unchecked'
SAY = {WRONG: 'This may be wrong', UNKNOWN: 'This number is not from your data', UNSURE: 'Not checked'}
NO_PROOF = 'The agree votes do not prove that the numbers are right.'

# ---- the numbers in a sentence

_MONTHS = 'january february march april may june july august september october november december'.split()
_MONTH = r'(?:' + '|'.join(f'{name[:3]}(?:{name[3:]})?' if name != 'may' else name for name in _MONTHS) + r'|sept)\.?'
_DATE = re.compile(rf'\b(?P<iso>\d{{4}}-\d\d-\d\d)(?:[T ]\d\d:\d\d(?::\d\d)?Z?)?|\b(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m1>{_MONTH})(?:,?\s+(?P<y1>\d{{4}}))?\b'
                   rf'|\b(?P<m2>{_MONTH})\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(?P<y2>\d{{4}})\b)?', re.I)
_ONES = 'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split()
_TENS = 'twenty thirty forty fifty sixty seventy eighty ninety'.split()
_WORDS = {**{word: at for at, word in enumerate(_ONES)}, **{word: 20 + 10 * at for at, word in enumerate(_TENS)}, 'hundred': 100, 'a hundred': 100, 'one hundred': 100, 'a dozen': 12, 'dozen': 12}
_WORD = rf'(?:(?:{"|".join(_TENS)})[\s-](?:{"|".join(_ONES[1:10])})|(?:a|one)\s+hundred|(?:a\s+)?dozen|{"|".join(sorted(_ONES + _TENS, key=len, reverse=True))}|hundred)'
_DIGITS = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
_BETWEEN = r'(?:(?:additional|extra|more|full|further|whole|spare|consecutive|calendar|short|long)\s+)?'
_UNIT = re.compile(rf"(?P<gap>\s*-?\s*){_BETWEEN}(?P<unit>%|percent(?:age\s+points?)?\b|per\s+cent\b|(?:business|working|trading)\s+days?\b|days?\b|weeks?\b|months?\b|years?\b|hours?\b|minutes?\b|quarters?\b"
                   r"|US\s+dollars?\b|dollars?\b|euros?\b|pounds?\b|rupees?\b|(?-i:[A-Z]{3})\b|[€£¥₹](?!\d))(?P<worth>['’](?:s\b)?)?", re.I)
_NUMBER = re.compile(rf'(?P<money>[$€£¥₹]\s?|\b(?:USD|EUR|GBP|INR)\s)?(?P<sign>(?<![\w)])[+\-−–])?(?P<digits>(?<![\w.]){_DIGITS})(?P<big>\s?(?:k|m|bn)\b|\s+(?:thousand|million|billion)\b)?|\b(?P<word>{_WORD})\b', re.I)
_A_WEEK = re.compile(r'\b(?:in|within|for|only|after|lasts?)\s+(?P<one>a\s+(?:single\s+)?(?P<unit>day|week))\b(?!\s*-)', re.I)
_VAGUE = re.compile(r'\b(?:half|halv(?:e|es|ing)|twice|doubl(?:e|es|ed|ing)(?![\s-]*check)|tripl(?:e|es|ed|ing)|(?:a|one|two|three)[\s-](?:third|quarter|fifth)s?\s+of|two-thirds|three-quarters|dozens|hundreds|thousands)\b', re.I)
# Not a statement about anything: "24/7", the "2." of a list, "step 2".
_NOT_A_FIGURE = re.compile(r'\b24\s*/\s*7\b|\A\s*\d{1,2}[.)]\s|\b(?:step|phase|option|stage|tier|priority|level|action|item|part)\s+(?:\d{1,2}|one|two|three|four)\b|\b(?:the|these|both|our)\s+two\s+suppliers\b|\bzero\b', re.I)
_SMALL_WORDS = set('a an the to and or for by of in at on before after until till from with without if when while is are was were will would can could may might than as but so not per each every that this which who it we its our more less left late early earlier later faster sooner slower short ahead instead between versus vs due because then now only'.split())
_BIG = {'k': 1000, 'thousand': 1000, 'm': 10 ** 6, 'million': 10 ** 6, 'bn': 10 ** 9, 'billion': 10 ** 9}
_CURRENCY = {'$': 'USD', '€': 'EUR', '£': 'GBP', '¥': 'JPY', '₹': 'INR', 'dollar': 'USD', 'dollars': 'USD', 'us dollars': 'USD', 'us dollar': 'USD', 'euro': 'EUR', 'euros': 'EUR', 'pound': 'GBP', 'pounds': 'GBP', 'rupee': 'INR', 'rupees': 'INR'}
_A_DAY = re.compile(r'\s*(?:/|\b(?:per|a|each|every)\b)\s*(?P<per>day|week|month|year)\b|\s+(?P<ly>daily|weekly|monthly)\b', re.I)

# value: a Decimal, a date, or None for "half". kind: day, percent, money, count, rate (a day), date, vague, other, or '' for a bare number.
# measure: written as "3-day". more: "3 more days". quiet: shown only when it is plainly wrong.
_Number = namedtuple('_Number', 'start end value kind places quiet measure more')
_Known = namedtuple('_Known', 'value kind text')                # one figure of the data, or one calculated fact
_Claim = namedtuple('_Claim', 'means who sure')                 # what the sentence says the number is


def _kind(unit):
    """(kind, factor) of a unit of the user's data. Weeks count as seven days."""
    folded = unit.casefold().strip()
    if re.fullmatch(r'days?(?: of (?:stock|supply|sales))?', folded):
        return 'day', 1
    if re.fullmatch(r'weeks?', folded):
        return 'day', 7
    if folded in ('%', 'percent'):
        return 'percent', 1
    if re.fullmatch(r'[$€£¥₹]|[A-Z]{3}', unit.strip()):
        return 'money', 1
    if re.fullmatch(r'.+(?:/|\s(?:per|a)\s)\s*day', folded):
        return 'rate', 1
    return ('other', 1) if re.fullmatch(r'(?:month|year|hour|minute)s?', folded) else ('count', 1)


def _numbers(text, nouns):
    """Every number in the text, in order. ``nouns`` are the things the user's data counts, such as units or shares."""
    found, taken = [], [match.span() for match in _NOT_A_FIGURE.finditer(text)]

    def free(start, end):
        return all(end <= first or start >= last for first, last in taken)

    def add(start, end, *rest, quiet=False):
        said = text[start:end].casefold()
        found.append(_Number(start, end, *rest, quiet, bool(re.search(r'-\s?(?:day|week|unit)\Z', said)), bool(re.search(r'\b(?:more|additional|extra)\b', said))))
        taken.append((start, end))
    for match in _DATE.finditer(text):
        if free(*match.span()):
            try:
                if match['iso']:
                    value = date.fromisoformat(match['iso'])
                else:
                    month = next(at for at, name in enumerate(_MONTHS, 1) if name[:3] == (match['m1'] or match['m2'])[:3].casefold())
                    value = date(int(match['y1'] or match['y2'] or 1), month, int(match['d1'] or match['d2']))
            except ValueError:
                value = None
            add(*match.span(), value, 'date', 0)
    for match in _VAGUE.finditer(text):
        if free(*match.span()):
            add(*match.span(), None, 'vague', 0)
    for match in _NUMBER.finditer(text):
        if not free(*match.span()):
            continue
        end, places = match.end(), 0
        if match['word']:
            word = ' '.join(match['word'].casefold().replace('-', ' ').split())
            tens, _, ones = word.partition(' ')
            value = Decimal(_WORDS[word] if word in _WORDS else _WORDS[tens] + _WORDS[ones])
        else:
            digits = match['digits'].replace(',', '')
            value, places = Decimal(digits), len(digits.partition('.')[2])
            if match['big']:
                value, places = value * _BIG[match['big'].strip().casefold()], 0
            if match['sign'] and match['sign'] != '+':
                value = -value
        unit, kind = _UNIT.match(text, end), ''
        if unit and re.fullmatch(r'[A-Z]{3}', unit['unit']) and unit['unit'] not in ('USD', 'EUR', 'GBP', 'INR', 'JPY', 'CHF', 'CAD', 'AUD', 'CNY'):
            unit = None                                        # "10 and", "3 PMs"
        if match['money']:
            kind = 'money'
        if unit and not (match['money'] and re.match(r'%|p|d|w', unit['unit'], re.I) and not unit['unit'].casefold().startswith(('dollar', 'pound'))):
            name, end = ' '.join(unit['unit'].casefold().split()), unit.end()
            if name.startswith(('%', 'percent', 'per cent')):
                kind = 'percent'
            elif re.fullmatch('days?', name):
                kind = 'day'
            elif re.fullmatch('weeks?', name):
                kind, value = 'day', value * 7
            elif name in _CURRENCY or re.fullmatch('[a-z]{3}', name):
                kind = 'money'
            else:
                kind = 'other'
        elif not match['money']:
            noun = re.compile(rf'\s*-?\s*{_BETWEEN}(?:daily\s+)?(?:{"|".join(map(re.escape, nouns))})\b', re.I).match(text, end) if nouns else None
            after = re.compile(r"[\s-]+([^\W\d_][\w'’]*)").match(text, end)
            if noun:
                rate = _A_DAY.match(text, noun.end())
                kind, end = 'count', noun.end()
                if rate or re.search('daily', noun[0], re.I):
                    per = (rate and (rate['per'] or rate['ly'])).casefold() if rate else 'day'
                    kind, end = ('rate' if per in ('day', 'daily', 'week', 'weekly') else 'other'), rate.end() if rate else end
                    value = value / 7 if per.startswith('week') else value
            elif re.compile(r'[^\W\d_]').match(text, end):
                kind = 'other'                                 # "3PL", "10x"
            elif after and after[1].casefold() not in _SMALL_WORDS and not after[1].casefold().endswith('ly'):
                kind = 'other'                                 # it counts something the data does not have
        if match['word'] and match['word'].casefold() == 'one' and not (unit or kind in ('count', 'rate')):
            continue                                           # "one of the suppliers"
        add(match.start(), end, value, kind, places)
    for match in _A_WEEK.finditer(text):
        if free(*match.span('one')):                           # said only when it is plainly wrong: "a week" is often just a phrase
            add(*match.span('one'), Decimal(7 if match['unit'].casefold() == 'week' else 1), 'day', 0, quiet=True)
    return sorted(found)


def _sentences(text):
    """The text cut after each sentence. Joined, the pieces are the text again, to the last space."""
    cuts, last = [], 0
    for match in re.finditer(r'[.!?…]+["”’)\]]*\s+(?=["“‘(\[]?[^\Wa-z_])|\n+', text):
        if match[0][0] == '.' and re.search(r'(?:\b(?:e\.g|i\.e|approx|vs|no|etc|incl|est|max|min|mr|ms|dr|st|inc|ltd|co|u\.s)|\A\s*\d{1,2})\Z', text[last:match.start()], re.I):
            continue
        cuts.append(text[last:match.end()])
        last = match.end()
    return [part for part in (*cuts, text[last:]) if part]


# ---- what the user's data and the facts say

class _Data:
    """The figures by meaning. ``truth`` holds only what is certain: one figure under a known name in its expected unit."""

    def __init__(self, doc):
        metrics, rows = doc['data']['metrics'], doc['data']['rows']
        self.pack, self.items, self.truth, self.labels, self.nouns = doc['pack']['id'], [], {}, [], set()
        self.dates = [self._date(row['timestamp']) for row in rows]
        roles = {}
        from core.seed_input import _line                      # the sentence the personas were given
        for at, metric in enumerate(metrics):
            role = next((role for role, names in NAMES.items() if metric['name'].casefold() in names), 'extra' if metric['name'].casefold() == 'backup_extra_cost' else '')
            kind, factor = _kind(metric['unit'])
            values = [Decimal(row['values'][at]) * factor for row in rows]
            said = [_line(self.pack, metric, row['values'][at])[2:] for row in rows]
            said = [line if line.endswith('.') else f'{label(metric["name"])}: {phrase(row["values"][at], metric["unit"])}.' for line, row in zip(said, rows)]
            self.items += [_Known(value, kind, line) for value, line in zip(values, said)][::-1]
            if kind in ('rate', 'count'):
                noun = re.split(r'\s*/|\s+(?:per|a)\s', metric['unit'].casefold())[0].strip()
                self.nouns |= {noun, noun.removesuffix('s'), noun.removesuffix('s') + 's'} - {''}
            roles.setdefault(role, []).append((kind, values, said))
            if not role or role in ('price',) and self.pack != 'finance':
                self.labels.append((label(metric['name']).casefold(), kind, values, said))
        self.nouns = sorted(self.nouns | {'unit', 'units', 'items', 'pieces'}, key=len, reverse=True)
        self.facts = self._facts(doc, metrics, rows)
        certain = {role: found[0] for role, found in roles.items() if role and len(found) == 1}
        if any(item['item'] == 'Calculations' for item in doc.get('skipped') or ()):
            certain = {}                                       # the rows are about different things, so no figure is "the" stock
        self._truths({role: (kind, values, said) for role, (kind, values, said) in certain.items()})
        typed = ' '.join([doc['tool']['question'], doc['fields'].get('question', ''), doc['fields'].get('brief', '')])
        self.items += [_Known(item.value, item.kind, '') for item in _numbers(typed, self.nouns) if item.value is not None]

    @staticmethod
    def _date(text):
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None

    @staticmethod
    def _facts(doc, metrics, rows):
        """The facts on screen, and those the user took out of the text: they are still what the data says."""
        facts = list(doc.get('facts') or ())
        if removed := doc['fields'].get('removed'):
            mixed = any(item['reason'] == MIXED for item in doc['left_out'])
            facts += [fact for fact in calculate(doc['pack']['id'], metrics, [{'moment': at, 'values': row['values']} for at, row in enumerate(rows)], mixed)[0]
                      if fact['id'] in removed and fact['id'] not in [item['id'] for item in facts]]
        return {fact['id']: fact for fact in facts}

    def _set(self, means, who, value, kind, text):
        self.truth.setdefault(means, {})[who] = (value, text)
        self.items.insert(0, _Known(abs(value), kind, text))

    def _truths(self, certain):
        days = {role: (values[-1], said[-1]) for role, (kind, values, said) in certain.items() if kind == 'day'}
        for role, means, who in (('stock', 'stock', ''), ('supply', 'stock', ''), ('disruption', 'disruption', ''), ('lead', 'lead', 'current'), ('delay', 'delay', 'current'), ('backup', 'wait', 'backup')):
            if role in days and (role in ('supply', 'disruption')) == (self.pack == 'defense'):
                self._set(means, who, *days[role][:1], 'day', days[role][1])
        for key, who in (('current', 'current'), ('backup', 'backup'), ('cover', '')):
            if fact := self.facts.get(key):
                self._set('left', who, Decimal(fact['formula'].rsplit('= ', 1)[-1]), 'day', fact['text'])
            if units := self.facts.get(f'{key}_units'):
                self._set('missed', who, Decimal(units['formula'].rsplit('= ', 1)[-1]), 'count', units['text'])
        if fact := self.facts.get('wait'):
            self._set('wait', 'current', Decimal(fact['formula'].rsplit('= ', 1)[-1]), 'day', fact['text'])
        if self.pack == 'supply_chain':
            if 'sales' in certain and certain['sales'][0] == 'rate':
                self._set('sales', '', certain['sales'][1][-1], 'rate', certain['sales'][2][-1])
            if 'extra' in certain and certain['extra'][0] == 'percent':
                self._set('extra', 'backup', certain['extra'][1][-1], 'percent', certain['extra'][2][-1])
        self.prices = certain['price'][1] if self.pack == 'finance' and 'price' in certain and all(self.dates) else []
        self.spans = []
        if self.prices and self.facts:
            for key, start in (('change', 0), ('last_change', -2)):
                if fact := self.facts.get(key):
                    first, last = self.prices[start], self.prices[-1]
                    self._set(key, '', last - first, 'money', fact['text'])
                    if first > 0:
                        self._set(key + '_percent', '', (last - first) / first * 100, 'percent', fact['text'])
            for key in ('high', 'low'):
                if fact := self.facts.get(key):
                    self._set(key, '', max(self.prices) if key == 'high' else min(self.prices), 'money', fact['text'])
            whole = (self.dates[-1] - self.dates[0]).days
            self.spans = [Decimal(span) for span in (len(self.prices), whole, whole + 1)]
            self.items += [_Known(span, 'day', '') for span in self.spans]

    def has(self, number):
        """The figures and facts with this value in this unit. A number without a unit fits every unit."""
        if number.kind == 'date':
            return [_Known(day, 'date', '') for day in self.dates if day and _same_day(number.value, day)]
        return [] if number.value is None else [item for item in self.items if (not number.kind or not item.kind or item.kind == number.kind or {item.kind, number.kind} == {'count', 'rate'})
                                                and _equal(abs(number.value), abs(item.value), number.places, item.kind)]


def _same_day(said, day):
    return said is not None and (said.month, said.day) == (day.month, day.day) and said.year in (1, day.year)


def _equal(said, value, places, kind):
    """A percentage may be rounded to the digits that were written; every other number must be the same."""
    if said == value:
        return True
    try:
        return kind == 'percent' and value.quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP) == said
    except InvalidOperation:
        return False


# ---- what the sentence says a number is. "#" is the number with its unit, "~" is any other number.

_FILL = r'(?:(?:a|an|the|only|just|about|approximately|approx\.?|roughly|around|nearly|almost|another|at|least|most|more|than|less|fewer|over|under|up|to|full|total|of|estimated|mere|some|exactly|currently|now|also|still|be|is|are|was|will|would|can|could|by|merely|maximum|its|our|your|further|additional|expected|likely|remaining|current|approximate|next)\s+){0,6}'
_GAP = r'[^~#;,]{0,40}?'
_STOCK = r'(?:stocks?|inventor(?:y|ies)|suppl(?:y|ies)|reserves?|provisions|stockpiles?)'
_OUT = rf'(?:r[ua]n(?:s|ning)?\s+(?:out|dry|short)|deplet\w+|exhaust\w*|us(?:e|es|ed|ing)\s+up|stock[\s-]?outs?|out\s+of\s+{_STOCK}|(?:be|is|are)\s+gone|(?:drop|fall|go|get|hit|reach)\w*\s+(?:to\s+)?zero|zero\s+stock)'
_NONE = rf'(?:without\s+(?:any\s+)?{_STOCK}|(?:with\s+)?no\s+{_STOCK}|out\s+of\s+{_STOCK})'
_LACK = rf'(?:gap|shortfall|shortage|stock[\s-]?outs?|deficit|short(?!\s*-?\s*(?:term|er\b|en|list))\b|{_NONE})'
_SPARE = r'(?:buffer|cushion|margin|surplus|to\s+spare|spare|headroom|leeway)'
_COMING = (r'(?:(?:the|its|our|any|their|a)\s+)?(?:(?:next|new|current|delayed|late|expected|first|normal|scheduled|incoming|replacement|back-?up|supplier[\'’]?s?)\s+)*'
           r'(?:deliver\w*|shipments?|arriv\w*|orders?|replenish\w*|resuppl\w*|goods|restock\w*|supplies|supplier\b)')
_DISRUPTION = r'(?:disruptions?|outage|blockade|crisis|interruption)'
_THE_END = rf'(?:(?:the|its|a)\s+)?(?:(?:end|expected|estimated)\s+(?:of\s+)?(?:the\s+)?)*(?:~\s+)?{_DISRUPTION}'
_LATER = r'(?:before|ahead\s+of|prior\s+to|short\s+of|earlier\s+than)'
_WAIT = r'(?:deliver(?:s|y|ed|ies|ing)?|arriv\w+|lead[\s-]?times?|shipments?|shipping|transit|waiting\s+time|wait\s+(?:is|of)|replenish\w*)'


def _patterns(*lines):
    return [(means, re.compile(words)) for means, words in lines]


_LEFT = (
    ('faster', rf'\b(?:reduc|increas|improv|shorten|extend|cut|lower|sav)\w*\s[^~#;,]{{0,60}}\bby\s+{_FILL}#'),            # a change, not the days themselves
    ('stock', rf'(?:{_OUT}){_GAP}#\s+away\b'),
    # days without stock
    ('short', rf'#\s+longer\s+than\s+(?:the\s+|our\s+)?{_STOCK}\b'), ('short', rf'\b(?:miss(?:es|ing|ed)?|los(?:e|es|ing|t)|unmet|cannot\s+be\s+met)\b[^#;,]*\b(?:over|for)\s+{_FILL}#'),
    ('short', rf'\b{_STOCK}\b{_GAP}\b(?:until|till)\s+{_FILL}#\s+{_LATER}\s+(?:{_COMING}|{_THE_END})'),
    ('short', rf'(?:{_OUT}){_GAP}#\s+(?:\w+\s+)?{_LATER}\s+(?:{_COMING}|{_THE_END})'),
    ('short', rf'(?:{_OUT})[^#;]{{0,60}}#\s+(?:\w+\s+)?{_LATER}\s+(?:{_COMING}|{_THE_END})'),
    ('short', rf'#\s+(?:\w+\s+)?{_LATER}\s+(?:{_COMING}|{_THE_END})[^#;]{{0,60}}(?:{_OUT})'),
    ('short', rf'(?:{_OUT}){_GAP}#\s+(?:too\s+)?(?:early|soon)\b'),
    ('short', rf'(?:deliver\w*|arriv\w*){_GAP}#\s+(?:after|later\s+than)\s+(?:the\s+)?{_STOCK}\s+(?:{_OUT})'),
    ('short', rf'#\s+(?:(?!of\b)\w+\s+){{0,2}}?{_LACK}'), ('short', rf'\b{_LACK}\s+{_FILL}(?:for|lasting|lasts?)?\s*{_FILL}#'),
    ('short', rf'{_LACK}\s+(?:of|in)\s+{_STOCK}\s+(?:of|for)\s+{_FILL}#'),
    # days to spare
    ('spare', rf'(?:deliver\w*|arriv\w*){_GAP}#\s+before\s+(?:the\s+)?(?:\w+\s+)?(?:{_STOCK}\s+(?:\w+\s+)?(?:{_OUT})|(?:we\s+)?{_OUT})'),
    ('spare', rf'#\s+(?:beyond|after|past|longer\s+than)\s+{_THE_END}'),
    ('spare', rf'#\s+(?:of\s+)?(?:\w+\s+){{0,2}}?{_SPARE}'), ('spare', rf'{_SPARE}\s+{_FILL}#'),
    ('spare', rf'#\s+(?:worth\s+)?(?:of\s+)?(?:{_STOCK}\s+)?(?:still\s+)?(?:left|remaining|available|on\s+hand)\s+(?:when|after|upon|once|on\s+arrival|by\s+the\s+time|at\s+(?:the\s+)?(?:deliver|arriv))'),
    ('spare', rf'(?:deliver\w*|arriv\w*|shipment)\s+{_GAP}\bwith\s+{_FILL}#'), ('spare', rf'(?:deliver\w*|arriv\w*)\b[^#;,]{{0,40}}\bwith\s+{_FILL}#\s+(?:worth\s+)?of\s+{_STOCK}'), ('spare', rf'\bleav(?:es|ing|e)\s+(?:us\s+)?(?:with\s+)?{_FILL}#\s+(?:worth\s+)?of\s+{_STOCK}'))
_DAYS = {'supply_chain': _patterns(*_LEFT,
    ('faster', r'#\s+(?:faster|sooner|quicker|earlier|shorter|less)\b'), ('faster', rf'(?:faster|sooner|quicker|shorter|earlier|sav(?:es|ing|e))\s+{_FILL}#'),
    ('delay', r'#\s+(?:\w+\s+)?(?:late\b|delay\w*|behind\b|overdue|slippage|slip\b)'), ('delay', rf'\bdelay\w*\s+(?:has\s+)?(?:adds?|added|adding)\s+{_FILL}#'),
    ('stock', rf'(?:{_OUT})\s+(?:(?:the\s+|our\s+|all\s+)?{_STOCK}\s+)?{_FILL}(?:(?:begin|start|occur|happen|hit|come)\w*\s+)?(?:in|within|after|for|by\s+day|on\s+day)\s+{_FILL}#'), ('stock', rf'\b{_STOCK}\b{_GAP}\b(?:lasts?|lasting|covers?|holds?|suffices?|sufficient|enough|sustains?|supports?)\s+(?:operations\s+)?(?:for\s+)?{_FILL}#'),
    ('stock', rf'#\s+(?:worth\s+)?(?:of\s+)?(?:\w+\s+){{0,2}}?{_STOCK}\b(?!\s+(?:chain|disrupt))'), ('stock', rf'\b{_STOCK}(?:\s+(?:on\s+hand|levels?|cover(?:age)?|position|available|left|remaining|reserve))?\s+{_FILL}(?:for\s+)?{_FILL}#'),
    ('stock', rf'#\s+(?:left\s+|remaining\s+)?(?:until|before|till)\s+(?:the\s+)?(?:(?:{_STOCK}|we)\s+)?(?:{_OUT})'),
    ('delay', rf'\b(?:delay\w*|late|slipp\w*|slips?|behind\s+schedule|overdue)\s+(?:(?:of|from|by)\s+(?:the\s+|our\s+)?(?:current\s+|existing\s+)?supplier\s+)?{_FILL}#'),
    ('wait', r'#\s+(?:that\s+)?(?:we|you)\s+(?:must|have\s+to|will|need\s+to)\s+wait'), ('wait', rf'~\s+to\s+#\s+(?:\w+\s+)?{_WAIT}'), ('wait', rf'\b{_WAIT}{_GAP}\b(?:in|within|is|are|of|to|at|takes?|taking|after|for|by|be|reach(?:es)?|=)\s+{_FILL}#'), ('wait', rf'\b(?:takes?|taking|needs?|requires?)\s+{_FILL}#'),
    ('wait', rf'#\s+(?:\w+\s+)?(?:{_WAIT}|wait\b|turnaround|to\s+(?:deliver|arrive|receive))'), ('wait', rf'\bdeliver\w*\s+{_FILL}#')),
    'defense': _patterns(*_LEFT,
    ('disruption', rf'(?:~|#)?\s*{_DISRUPTION}{_GAP}\b(?:lasts?|lasting|of|is|for|takes?|continues?|be|duration)\s+{_FILL}#'), ('disruption', rf'#\s+(?:long\s+)?(?:(?:of|for)\s+)?(?:the\s+|a\s+)?(?:\w+\s+)?{_DISRUPTION}\b(?!\s+(?:exercise|plan|risk))'),
    ('disruption', r'~\s+of\s+the\s+(?:full\s+)?#'),
    ('stock', rf'(?:{_OUT})\s+(?:(?:the\s+|our\s+|all\s+)?{_STOCK}\s+)?{_FILL}(?:(?:begin|start|occur|happen|hit|come)\w*\s+)?(?:in|within|after|for|by\s+day|on\s+day)\s+{_FILL}#'), ('stock', rf'\b{_STOCK}\b{_GAP}\b(?:lasts?|lasting|covers?|holds?|suffices?|sufficient|enough|sustains?|supports?)\s+(?:operations\s+)?(?:for\s+)?{_FILL}#'),
    ('stock', rf'#\s+(?:worth\s+)?(?:of\s+)?(?:\w+\s+){{0,2}}?{_STOCK}\b(?!\s+(?:chain|disrupt))'), ('stock', rf'\b{_STOCK}(?:\s+(?:on\s+hand|levels?|cover(?:age)?|available|left|remaining))?\s+{_FILL}(?:for\s+)?{_FILL}#'))}
_UNITS = _patterns(
    ('missed', rf'{_LACK}\s+(?:will\s+|would\s+)?(?:costs?|means?|equals?|totals?|leads?\s+to)\s+{_FILL}#'), ('missed', rf'\bstock[\s-]?outs?\s+{_FILL}#'),
    ('sales', rf'(?:daily\s+(?:sales|demand)|(?:sales|demand)\s+(?:per|a)\s+day)\s+{_FILL}#'), ('sales', r'#\s+(?:of\s+|in\s+)?daily\s+(?:sales|demand)'),
    ('missed', r'#\s+(?:of\s+)?(?:\w+\s+)?(?:gap|shortfall|shortage|deficit|short\b|unmet|lost|missed|cannot|can\s?not|can[\'’]t|backlog)'), ('missed', r'#\s+of\s+(?:demand|sales|lost|unmet)'),
    ('missed', rf'\b(?:gap|shortfall|shortage|deficit|short|los(?:e|es|ing|s|t)|miss(?:es|ing|ed)?|unmet|unable\s+to\s+(?:meet|serve|fulfil\w*)|cannot\s+(?:meet|serve|fulfil\w*))\s+(?:(?:demand|sales)\s+)?{_FILL}#'))
_COST = r'(?:costs?|costlier|expens\w+|pric\w+|premium|surcharge|mark-?up|charg\w+)'
_CHEAPER = r'(?:cheaper|less|lower|savings?|reduction|discount)'
_PERCENTS = _patterns(('cheaper', rf'\bsav(?:es|ing|e)\s+(?:us\s+)?{_FILL}#'),('cheaper', rf'#\s+(?:\w+\s+)?{_CHEAPER}'),
    ('extra', rf'\b{_COST}{_GAP}\s*\(?#'), ('extra', rf'#\s+(?:\w+\s+){{0,3}}?{_COST}'), ('extra', rf'\b(?:cost|price|pay|paying)\w*{_GAP}#\s+more'), ('extra', r'\bpay\w*\s+(?:\w+\s+){0,2}#\s+(?:more|extra)'))

_CURRENT = r'(?:current|existing|present|original|primary|main|regular|usual|late|delayed|our)\s+(?:supplier|vendor|source)|current\s+(?:delivery|shipment|order)\b'
_BACKUP = r'\bback-?\s?up\b|(?:alternative|alternate|secondary|second|new|other|replacement)\s+(?:supplier|vendor|source)|\bswitch(?:ing)?\b'
_OTHERS = r'(?:third|another|additional|more|fourth)[\s-]+(?:\w+\s+)?(?:supplier|vendor|source|party)'
_ANY = rf'(?:{_CURRENT}|{_OTHERS}|{_BACKUP})'
_WHO = re.compile(rf'(?P<current>{_CURRENT})|(?P<other>{_OTHERS})|(?P<backup>{_BACKUP})')
_ACROSS = re.compile(rf'switch\w*\s+(?:away\s+)?from\s+(?:the\s+|our\s+)?(?:{_CURRENT})')
_STOP = re.compile(r'[;,:]|\s[—–-]\s|\b(?:but|while|whereas|although|though)\b')
_INSTEAD = re.compile(rf'(?:instead\s+of|versus|vs\.?|compared\s+(?:to|with)|rather\s+than|against|down\s+from)\s+(?:the\s+)?(?:(?:{_CURRENT}|{_BACKUP})\S*\s+)?{_FILL}#')

_INSTEAD_OF = re.compile(r'\b(?:avoid|prevent|eliminat|clos(?:e|ing)|bridg|cover|fill|offset|mitigat|instead\s+of|rather\s+than|reduc|address|remov|solv)\w*[^#~]*#')

_TARGET = r'(?:increase|raise|boost|extend|expand|reduce|cut|lower|decrease|shorten|set|target|aim|limit|cap|add|order|allocate|reserve|ration|stretch|negotiate|speed|bring|move|adjust|grow|request|push|stockpile|plan|sell|buy|stop|exit|trim|hedge|use|review|wait|act|decide)'
_HOLD = r'(?:maintain|keep|ensure|secure|hold|build|establish|provide|achieve|have|get|create|prepare|guarantee|find|seek|consider)'
_ABOUT = r'(?:avoid\w*|prevent\w*|clos(?:e|ing)|bridg\w+|cover(?:ing)?|fill\w*|offset\w*|mitigat\w+|eliminat\w+|absorb\w*|handl\w+|address\w*|despite|given|due|because|since|as|before|accept\w*|account\w*|the|this|that|its|our|their|\w+[\'’]s)'
_GOVERNS = re.compile(rf'(?P<target>(?:\A\W*(?:\w+ly\s+)?|\b(?:to|and|should|must|or|then)\s+(?:\w+ly\s+)?){_TARGET}\b)|(?P<hold>(?:\A\W*(?:\w+ly\s+)?|\b(?:to|and|should|must|or|then)\s+(?:\w+ly\s+)?){_HOLD}\b)|(?P<about>\b{_ABOUT}\b)')
_SO_THAT = re.compile(rf'\b(?:to|by|of|at|for|up\s+to|at\s+least)\s+{_FILL}#')
_NEED = re.compile(r'\b(?:need\w*|requir\w+|request\w*|want\w*|ask\w*)\b[^#]*#')
_NOT = re.compile(r"\b(?:not|never|no\s+longer|nor|neither|cannot|unlikely)\b|n[’']t\b")
_NOT_A_NOT = re.compile(rf'(?:cannot|can\s?not|can[’\']t|unable\s+to)\s+(?:be\s+)?(?:meet|met|serve\w*|fulfil\w*|cover\w*)|{_NONE}|not\s+only|if\s+(?:we|you)\s+do\s+not\s+\w+|(?:we|you)\s+cannot\s+\w+')
_IF = re.compile(r'\b(?:if|unless|suppose|supposing|assuming|in\s+case|should\s+the|scenario|in\s+the\s+event)\b')
_SAME_AS_NOW = re.compile(r'\b(?:do\s+(?:nothing|not)|don[’\']t|no\s+(?:action|change)|nothing\s+(?:changes|is\s+done)|stay\w*|remain\w*|continue\w*|switch\w*|keep\w*|rel(?:y|ying))\b')
_ROUGH = re.compile(r'\b(?:about|approximately|approx\.?|roughly|around|nearly|almost|circa|some|estimated)\s+(?:a\s+|the\s+)?#')
_BOUND = re.compile(r'\b(?:(?P<more>more\s+than|over|at\s+least|exceed(?:s|ing)?|above|longer\s+than|greater\s+than|beyond)|(?P<less>less\s+than|under|fewer\s+than|at\s+most|up\s+to|no\s+more\s+than|below|no\s+longer\s+than))\s+(?:the\s+|a\s+)?#')
_RANGE = re.compile(r'(?:~\s*(?:-|–|—|to|or)\s*#|#\s*(?:-|–|—|to|or)\s*~|between\s+(?:~\s+and\s+#|#\s+and\s+~))')
_FROM_TO = re.compile(r'(?:from\s+(?P<a>[#~])\s+(?:down\s+|up\s+)?to\s+(?P<b>[#~])|between\s+(?P<c>[#~])\s+and\s+(?P<d>[#~]))')
_NORMALLY = re.compile(r'\b(?:normal(?:ly)?|usual(?:ly)?|standard|typical(?:ly)?|original(?:ly)?|planned|regular(?:ly)?|promised|agreed)\b')

_UP = r'(?:r[oi]se[ns]?|rising|up|increas\w+|gain\w*|climb\w*|jump\w*|gr[oe]w\w*|surg\w+|higher|upward\w*|appreciat\w+)'
_DOWN = r'(?:f[ae]ll\w*|down|decreas\w+|declin\w+|drop\w*|los[ts]\w*|slip\w*|slid\w*|lower|plung\w+|downward\w*|dip\w*|depreciat\w+)'
_MOVE = rf'(?:(?P<up>\b{_UP}\b)|(?P<down>\b{_DOWN}\b)|(?P<any>\b(?:chang\w+|mov\w+)\b))'
_MOVED = (re.compile(rf'{_MOVE}\s+(?:(?:in|of)\s+(?:the\s+)?(?:share\s+|stock\s+)?price\s+)?(?:(?:by|of|is|was|a|an|the|about|around|nearly|almost|approximately|roughly|only|just|over|more|than|slightly|sharply)\s+){{0,4}}#(?!\s*%)'), re.compile(rf'#\s+(?:(?!before|after|then|and|but|while)\w+\s+)?{_MOVE}'))
_SAID = re.compile(r'\b(?:rose|risen|fell|fallen|gained|dropped|declined|climbed|jumped|increased|decreased|lost|grew|grown|surged|plunged|slipped|is|was|has|have|had|shows?|showed|fluctuated|ranged|moved|volatile)\b')
_LEVELS = _patterns(('high', rf'\b(?:highest|high|highs|peak\w*|maximum)\s+(?:\w+\s+){{0,2}}?{_FILL}#'), ('high', r'#\s+(?:high|peak|maximum)\b'), ('low', rf'\b(?:lowest|low|lows|minimum|bottom)\s+(?:\w+\s+){{0,2}}?{_FILL}#'), ('low', r'#\s+(?:low|minimum)\b'),
    ('now', rf'\b(?:current|latest|last|today[\'’]?s?|newest|present|recent|closing)\s+(?:\w+\s+)?price\s+{_FILL}#'), ('now', rf'\b(?:now|currently)\s+{_FILL}#'), ('now', rf'\bprice\s+(?:is|of|at|stands\s+at|is\s+now|is\s+currently)\s+{_FILL}#'), ('now', rf'{_MOVE}\s+(?:~\s+)?(?:\(\s*~\s*\)\s+)?to\s+{_FILL}#'))
_ADVICE = re.compile(r'\b(?:stop\W?loss\w*|stop\s+order|target\w*|threshold|trigger\w*|alert\w*|limit\s+order|take\W?profit|entry|exit)\b')
_ELSE = re.compile(r'\b(?:volumes?|interest|inflation|markets?|exposure|revenues?|costs?|liquidity|rates?|portfolio|position)\b')


def _mask(text, numbers, at):
    """The sentence in small letters with "#" for the number in question and "~" for the others."""
    out, last, text = [], 0, text.replace('#', ' ').replace('~', ' ')
    for index, number in enumerate(numbers):
        out += [text[last:number.start], '#' if index == at else '~']
        last = number.end
    # A masked "3-day" or "3 days'" stands for the whole measure, so the patterns need no other forms of it.
    return re.sub(r'\s+', ' ', re.sub(r"([#~])[-‑'’]+(?=\w|\s)", r'\1 ', ''.join(out + [text[last:]]).casefold().replace('#’s', '#')))


def _clause(masked):
    """The part of the sentence around the number, between commas and words such as "while"."""
    at, start, end = masked.index('#'), 0, len(masked)
    for match in _STOP.finditer(masked):
        if match.end() <= at:
            start = match.end()
        elif match.start() > at:
            end = match.start()
            break
    return masked[start:end]


def _who(masked):
    """(whose number, sure): the supplier named nearest before it in its clause, then after it, then in the rest of the sentence."""
    def named(text):
        return [(match.start(), match.lastgroup) for match in _WHO.finditer(text)]
    masked = _ACROSS.sub('backup', masked)
    clause = _clause(masked)
    if said := re.search(rf'#\s+(?:\w+\s+)?(?:for|from|by|with|of|at)\s+(?:the\s+|our\s+)?(?:{_WHO.pattern})', clause):
        return next(name for name, value in said.groupdict().items() if value), True
    for text, sure in ((clause, True), (masked, False)):
        at, found = text.index('#'), named(text)
        before = [name for start, name in found if start < at]
        found = [(start, name) for start, name in found if start < at or '~' not in text[at:start]]            # behind another number, it is that one's
        if found:
            return (before or [found[0][1]])[-1], sure and bool(before) and len({name for _, name in found}) == 1
    return None, False


def _claims(masked, number, data, before):
    """Everything the patterns read into the number, the surest first. ``before`` is the claim of the number in front of it."""
    if before and (_INSTEAD.search(masked) or re.search(r'~\s*\(\s*#', masked) and before.means in ('moved', 'stock')):
        who, _ = _who(masked)
        named = re.search(rf'{_ANY}\S*\s+{_FILL}#|#\s+(?:for|from|by|with)\s+(?:the\s+|our\s+)?{_ANY}', masked)
        other = who if named else {'current': 'backup', 'backup': 'current'}.get(before.who)
        return [before if '(' in masked[:masked.index('#')][-3:] else _Claim(before.means, other, False)]
    who, sure = _who(masked) if data.pack == 'supply_chain' else ('', True)
    lost = _INSTEAD_OF.search(_clause(masked)) and data.pack == 'supply_chain'      # "switch to the backup to avoid the 3-day gap": not the backup's gap
    kinds = [_DAYS[data.pack]] * (number.kind in ('day', '')) + [_UNITS] * (number.kind in ('count', '')) + [_PERCENTS] * (number.kind == 'percent' and data.pack == 'supply_chain') if data.pack in _DAYS else []
    return [_Claim(means, None, False) if lost and means in ('short', 'missed') else _Claim(means, who, sure) for lines in kinds for means, words in lines if words.search(masked)]


def _candidates(claim, data):
    """[(value, text)] the number could truthfully be, for what the sentence says it is."""
    truth, means, who = data.truth, claim.means, claim.who
    if means in ('stock', 'disruption', 'sales'):
        return list(truth.get(means, {}).values())
    if means in ('short', 'spare'):
        left = truth.get('left', {})
        sided = {name: (-value if means == 'short' else value, text) for name, (value, text) in left.items()}
        if who in sided:
            return [sided[who]]
        return [] if who else [item for item in sided.values() if item[0] > 0] or list(sided.values())
    if means == 'missed':
        found = truth.get('missed', {})
        left = truth.get('left', {})
        return [found[who]] if who in found else [(Decimal(-1), left[who][1])] if who in left and found else [] if who else list(found.values())
    if means == 'delay':
        return [truth['delay']['current']] if 'delay' in truth and who in ('current', None) else []
    if means == 'wait':
        return [truth['wait'][who]] if who in truth.get('wait', {}) else []
    if means == 'extra':
        return [truth['extra']['backup']] if 'extra' in truth and who in ('backup', None) else []
    return []


def _verdict(number, masked, claims, data):
    """(kind or '', the correct facts) for one number whose meaning may be known."""
    known = data.has(number)
    otherwise = (UNSURE if known else UNKNOWN), []
    clause, value = _clause(masked), number.value
    if value is None:
        return UNSURE, []
    if not claims:
        return otherwise
    claim = claims[0]
    if re.search(rf'(?:{_OUT})\s+{_FILL}(?:in|within|after)\s+{_FILL}#\s+{_LATER}', masked):
        return UNSURE, []                                      # "runs out in 3 days before the delivery": it can mean both
    governs = [match.lastgroup for match in _GOVERNS.finditer(clause[:clause.index('#')])]
    # "Increase stock to cover the 3-day gap" names a fact; "increase the buffer to 3 days" sets a target.
    target = bool(governs) and 'target' in governs and (governs[-1] == 'target' or bool(_SO_THAT.search(clause)) and not re.search(r'\b(?:the|this|that|its|our|their)\s+(?:\w+\s+)?#', clause) and governs[-1] != 'hold')
    hold = bool(governs) and governs[-1] == 'hold'
    # "not enough for the 30-day disruption" says nothing against the 30 days; "will not last 24 days" does.
    negative = bool(_NOT.search(_NOT_A_NOT.sub(' ', clause[:clause.index('#')]))) and (not number.measure or bool(re.search(r'\bnot\s+(?:a|an)\s+#', clause)))
    if claim.means in ('stock', 'spare') and (number.more or _NEED.search(clause)):
        hold = True                                            # "we need 20 more days of supplies" is not what there is
    condition = _IF.search(masked)
    if condition:
        inside = condition.start() < masked.index('#') and not re.search(r'[,;]|\bthen\b', masked[condition.end():masked.index('#')])
        condition = inside or not _SAME_AS_NOW.search(masked)
    if claim.means == 'faster':                                # a difference of two facts, so it is recognised but never called wrong
        waits, lead = data.truth.get('wait', {}), data.truth.get('lead', {})
        left = data.truth.get('left', {})
        gains = [item['current'][0] - waits['backup'][0] for item in (waits, lead) if 'current' in item and 'backup' in waits]
        gains += [left['backup'][0] - left['current'][0]] if len(left) == 2 else []
        return ('', []) if value in gains and not (negative or target) else otherwise
    if claim.means == 'cheaper':
        truth = _candidates(_Claim('extra', None, False), data)
        words = re.search(rf'\b{_COST}\b|cheaper|\bsav', masked)
        return (WRONG, [truth[0][1]]) if truth and words and truth[0][0] > 0 and claim.who in ('backup', None) and not (target or hold or negative or condition) else otherwise
    if claim.means == 'extra' and claim.who == 'current' and claim.sure and 'extra' in data.truth and not (target or negative or condition) and re.search(rf'costs?\s+{_FILL}#\s+(?:more|extra)', masked):
        return WRONG, [data.truth['extra']['backup'][1]]
    if claim.means == 'wait':
        waits, lead = data.truth.get('wait', {}), data.truth.get('lead', {}).get('current')
        if claim.who in ('current', None) and lead and _NORMALLY.search(clause):
            return _compare(number, masked, [lead], data, target, hold, negative, condition, claim, otherwise)
        if claim.who == 'current' and lead and value == lead[0] and 'current' in waits and waits['current'][0] != value:
            return UNSURE, []                                  # its normal time, without saying that it is late now
        if claim.who is None:
            if 'current' in waits and value == waits['current'][0]:
                return '', []
            if known:
                return UNSURE, []
            claim = claim._replace(who='current')
    truth = _candidates(claim, data)
    if not truth:
        return otherwise
    return _compare(number, masked, truth, data, target, hold, negative, condition, claim, otherwise, claims[1:])


def _compare(number, masked, truth, data, target, hold, negative, condition, claim, otherwise, others=()):
    bound, value = _BOUND.search(masked), number.value
    if any(value == true for true, _ in truth):
        return otherwise if target or negative or bound and not re.search(r'at\s+least|at\s+most|up\s+to|\bthe\s+#' + r'|over\s+#' * (claim.means == 'short'), bound[0]) else ('', [])
    if bound:                                                  # "more than 20 days" is true for 21, but 20 is not a figure of the user
        held = all(true > value if bound['more'] else true < value for true, _ in truth)
        if held:
            return otherwise
    if target or hold or negative or condition or _RANGE.search(masked):
        return ('', []) if number.more and any(value == true for true, _ in _candidates(_Claim('short', None, False), data)) else otherwise
    if _ROUGH.search(masked) and any(abs(value - true) <= abs(true) * Decimal('.15') for true, _ in truth):
        return otherwise
    if any(value == true for other in others if other.means != claim.means for true, _ in _candidates(other, data)):
        return UNSURE, []                                      # another reading of the same words fits
    if claim.means == 'spare' and value in [true for true, _ in _candidates(_Claim('stock', '', True), data)]:
        return UNSURE, []                                      # all the stock can be called a buffer too
    if claim.means == 'stock' and re.search(rf'#\s+(?:worth\s+)?of\s+{_STOCK}\s+(?:left|remaining|available|still)', masked) and value in [true for true, _ in _candidates(_Claim('spare', None, False), data)]:
        return UNSURE, []
    if not claim.sure and claim.who and any(value == true for who in ('current', 'backup') for true, _ in _candidates(claim._replace(who=who), data)):
        return UNSURE, []                                      # it fits the other supplier, and the sentence names both
    facts = [text for _, text in truth]
    return WRONG, facts + [item.text for item in data.has(number) if item.text and item.text not in facts][:1]


# ---- prices

def _price(number, masked, data, numbers, before):
    """(kind or '', facts, claim) for a number in the finance pack, or None when it is not about the price."""
    clause, value, truth = _clause(masked), number.value, data.truth
    known = data.has(number)
    otherwise = (UNSURE if known else UNKNOWN), [], None
    if number.kind == 'day' and data.prices and value in data.spans and re.search(rf'\b(?:over|during|in|across|within|for)\s+(?:the\s+)?(?:(?:past|last|latest|first|these)\s+)?#', masked) and _SAID.search(masked) and not _IF.search(masked):
        return '', [], None                                    # "over the last four days": the rows
    if not data.prices or not truth or number.kind not in ('money', 'percent', '') or value is None:
        return None
    if _ELSE.search(clause[:clause.index('#')]) and not re.search(r'\bprices?\b', clause):
        return None
    about = re.search(r'\b(?:prices?|shares?|stock|value|asset)\b', masked)
    planned = _ADVICE.search(clause) or _IF.search(masked) or _NOT.search(clause) or any(match.lastgroup in ('target', 'hold') for match in _GOVERNS.finditer(clause[:clause.index('#')]))
    advised = otherwise if planned else None
    if before and before.means == 'moved' and re.search(r'~\s*\(\s*#', masked):
        moved = before.who
    else:
        match = next((found for words in _MOVED if (found := words.search(clause))), None)
        moved = match and next(name for name, said in match.groupdict().items() if said)
    if number.kind == 'money' and value == data.prices[-1] and not planned and (re.search(rf'{_MOVE}[^#]*\bto\s+{_FILL}#', masked) or re.search(rf'\b(?:clos\w+|end(?:s|ed)|stands?|stood)\s+{_FILL}#', masked)):
        return '', [], None
    if moved and number.kind != '' or moved and re.search(r'\bby\s+#', clause):
        ending = '_percent' if number.kind == 'percent' else ''
        sign = -1 if moved == 'down' else 1
        said = [(key, *truth[key + ending]['']) for key in ('change', 'last_change') if key + ending in truth]

        def fits(true):
            return _equal(value if value < 0 else value * sign, true, number.places, 'percent' if ending else '') or moved == 'any' and _equal(abs(value), abs(true), number.places, 'percent' if ending else '')
        fit = [key for key, true, _ in said if fits(true)]
        if advised:
            return advised
        if fit:
            recent, whole = re.search(r'\b(?:last|latest|recent\w*|yesterday|previous)\b', masked), re.search(r'\b(?:period|overall|total|since|first|entire|whole)\b', masked)
            if len(said) == 2 and len(fit) == 1 and (recent and not whole and fit == ['change'] or whole and not recent and fit == ['last_change']):
                return UNSURE, [], None
            return '', [], _Claim('moved', moved, True)
        spans = [(first, last) for at, first in enumerate(data.prices) for last in data.prices[at + 1:]]
        if any(first > 0 and fits((last - first) / first * 100 if ending else last - first) for first, last in spans):
            return UNSURE, [], None                            # it fits two other rows
        if said and about and _SAID.search(clause) and not _ROUGH.search(clause):
            return WRONG, list(dict.fromkeys(text for _, _, text in said)), None
        return otherwise
    if number.kind == 'percent':
        return otherwise
    days = [item for item in numbers if item.kind == 'date']
    if len(days) == 1 and sum(item.kind == 'money' for item in numbers) == 1 and re.search(r'\bprice|trad|clos|stood|was\b', masked) and not planned:
        at = [index for index, day in enumerate(data.dates) if _same_day(days[0].value, day)]
        if len(at) == 1:
            line = f'Price on {data.dates[at[0]]:%-d %B %Y}: {show(data.prices[at[0]])}.'
            return ('', [], _Claim('dated', '', True)) if data.prices[at[0]] == value else (WRONG, [line], None)
    if pair := _FROM_TO.search(masked):
        spot = [index for index, item in enumerate(numbers) if item.kind != 'date']
        here = next(index for index, item in enumerate(numbers) if item is number)
        place = spot.index(here)
        first = pair['a'] == '#' or pair['c'] == '#'
        other = numbers[spot[place + 1 if first else place - 1]] if 0 <= (place + 1 if first else place - 1) < len(spot) else None
        if other is not None and other.value is not None:
            low, high = (value, other.value) if first else (other.value, value)
            ends = [(data.prices[0], data.prices[-1]), (data.prices[-2], data.prices[-1])] if pair['a'] else [(min(data.prices), max(data.prices)), (max(data.prices), min(data.prices))]
            if (low, high) in ends and not planned:
                return '', [], None
            return otherwise
    level = next((means for means, words in _LEVELS if words.search(clause)), None)
    if advised or not level:
        return advised or otherwise
    true, text = (data.prices[-1], f'Newest price: {show(data.prices[-1])}.') if level == 'now' else truth.get(level, {}).get('', (None, ''))
    if true is None:
        return otherwise
    if value == true:
        return '', [], None
    return (WRONG, [text], None) if about and not _BOUND.search(masked) and not _ROUGH.search(masked) else otherwise


def _named(number, masked, data):
    """A figure under the user's own name, such as "Volume": (kind or '', facts), or None."""
    clause = _clause(masked)
    for name, kind, values, said in data.labels:
        words = re.escape(name).replace(r'\ ', r'\s+')
        if (number.kind and number.kind != kind) or not re.search(rf'\b{words}\b', clause):
            continue
        pair = _FROM_TO.search(clause)
        if pair and pair['a'] and number.value == values[0 if pair['a'] == '#' else -1] and len(values) > 1:
            return '', []
        near = re.search(rf'\b{words}\b\s+(?:(?:rose|fell|dropped|increased|decreased|grew|has|have|had|risen|fallen|sharply)\s+){{0,2}}(?P<is>is|are|was|were|of|at|to|stands\s+at|=)?\s*{_FILL}#|#\s+(?:of\s+|in\s+)?{words}\b', clause)
        if not near:
            continue
        if number.value == values[-1] and not _NOT.search(clause):
            return '', []
        planned = _IF.search(masked) or _NOT.search(clause) or _BOUND.search(masked) or _ROUGH.search(masked) or any(match.lastgroup in ('target', 'hold') for match in _GOVERNS.finditer(clause[:clause.index('#')]))
        if near['is'] in ('is', 'are', 'of', 'stands at') and number.value not in values and not planned:
            return WRONG, [said[-1]]
    return None


# ---- the check

def _judge(sentence, data):
    """The notes for one sentence."""
    numbers, notes, before = _numbers(sentence, data.nouns), [], None
    results = []
    for at, number in enumerate(numbers):
        masked, claim = _mask(sentence, numbers, at), None
        if number.kind == 'date':
            results.append([number, UNSURE if data.has(number) else UNKNOWN, []])
            continue
        if number.kind == 'vague' or number.value is None:
            results.append([number, UNSURE, []])
            continue
        named = _named(number, masked, data)
        price = _price(number, masked, data, numbers, before) if named is None and data.pack == 'finance' else None
        if named is not None:
            kind, facts = named
        elif price is not None:
            kind, facts, claim = price
        elif number.kind == 'rate':
            kind, facts = _rate(number, masked, data)
        else:
            claims = _claims(masked, number, data, before)
            kind, facts = _from_to(number, masked, numbers, at, data) or _verdict(number, masked, claims, data)
            claim = claims[0] if claims else None
        if not (number.quiet and kind != WRONG):
            results.append([number, kind, facts])
        before = claim
        if claim and claim.means == 'dated':                   # the price on that day was compared, so the day was too
            results = [[item, '' if item.kind == 'date' else was, why] for item, was, why in results]
    days = [item for item in results if item[0].kind == 'date']
    if len(days) == 2 and data.dates[0] and all(_same_day(item[0].value, day) for item, day in zip(days, (data.dates[0], data.dates[-1]))):
        days[0][1] = days[1][1] = ''                           # from the first row to the last
    dated = [item for item in results if item[0].kind == 'date']
    if len(dated) == 1 and len(numbers) == 2 and any(kind == '' and item.kind == 'money' for item, kind, _ in results):
        dated[0][1] = ''
    for number, kind, facts in results:
        note = {'kind': kind, 'say': SAY.get(kind), 'number': ' '.join(sentence[number.start:number.end].split()), 'facts': facts}
        if kind and note not in notes:
            notes.append(note)
    return notes


def _rate(number, masked, data):
    sales, otherwise = data.truth.get('sales', {}).get(''), ((UNSURE if data.has(number) else UNKNOWN), [])
    masked = _NOT_A_NOT.sub(' ', masked)
    if not sales or re.search(r'\b(?:capacity|suppliers?|produc\w+|deliver\w*|order\w*|ship\w*)\b', _clause(masked)):
        return otherwise
    planned = _IF.search(masked) or _NOT.search(_clause(masked)) or _BOUND.search(masked) or _ROUGH.search(masked) or any(match.lastgroup == 'target' for match in _GOVERNS.finditer(_clause(masked).split('#')[0]))
    if number.value == sales[0]:
        return otherwise if planned else ('', [])
    said = re.search(r'\b(?:sales|sell\w*|sold|demand|daily)\b', masked)
    return (WRONG, [sales[1]]) if said and not planned and not re.search(r'\bto\s+#', masked) else otherwise


def _from_to(number, masked, numbers, at, data):
    """"From 14 to 24 days": the normal time and the time with the delay, or one supplier's time and the other's."""
    pair = _FROM_TO.search(masked)
    if not pair or not pair['a'] or data.pack != 'supply_chain' or not re.search(rf'{_WAIT}|\bwait', masked):
        return None
    first = pair['a'] == '#'
    other = numbers[at + 1 if first else at - 1].value
    waits, lead = data.truth.get('wait', {}), data.truth.get('lead', {})
    ends = {(lead.get('current', (None,))[0], waits.get('current', (None,))[0]), *((item.get('current', (None,))[0], waits.get('backup', (None,))[0]) for item in (waits, lead))}
    return ('', []) if ((number.value, other) if first else (other, number.value)) in ends else None


def _count(kinds):
    parts = [(kinds.count(WRONG), 'may be wrong', 'may be wrong'), (kinds.count(UNKNOWN), 'is not from your data', 'are not from your data'), (kinds.count(UNSURE), 'was not checked', 'were not checked')]
    said = [f'{count} {one if count == 1 else many}' for count, one, many in parts if count]
    return ', '.join(said[:-1]) + (' and ' if len(said) > 1 else '') + said[-1]


def check(doc):
    """{'line', 'summary', 'actions', 'risks'}: the plan's own words in pieces, each with its notes, and one line for the top.

    A fault in here must not cost the user a finished run, so whatever cannot be read is "Not checked"."""
    try:
        data = _Data(doc)
    except Exception as error:                                 # noqa: BLE001 - see above
        LOG.warning('The figures of a plan could not be read for the number check (%s)', type(error).__name__)
        data = None

    def notes(sentence):
        try:
            return _judge(sentence, data)
        except Exception as error:                             # noqa: BLE001
            if data is not None:
                LOG.warning('A sentence of a plan could not be checked (%s)', type(error).__name__)
            found = list(dict.fromkeys(match[0] for match in re.finditer(r'[$€£¥₹]?\d[\d,.]*(?<=\d)%?', sentence)))
            return [{'kind': UNSURE, 'say': SAY[UNSURE], 'number': ', '.join(found), 'facts': []}] if found else []
    plan = doc['plan']
    read = {'summary': [{'text': part, 'notes': notes(part)} for part in _sentences(plan['summary'])],
            **{key: [[{'text': part, 'notes': notes(part)} for part in _sentences(text)] for text in plan[key]] for key in ('actions', 'risks')}}
    kinds = [note['kind'] for text in (read['summary'], *read['actions'], *read['risks']) for piece in text for note in piece['notes']]
    return {'line': f'Check the numbers in this plan: {_count(kinds)}. {NO_PROOF}' if kinds else '', **read}
