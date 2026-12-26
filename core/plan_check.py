"""Checks every number in a suggested plan against the user's data and the calculated facts. Plain code, never the model.

A number is compared by what the sentence says it is, not only by its value: "in 3 days" is wrong when the stock lasts 21 days,
although "3 days before the delivery" is a fact. For each number one of four things happens:

* it says the same as the data or a fact: nothing is shown (and nothing calls it correct);
* the sentence plainly says something the data contradicts: ``wrong``, with the correct fact;
* the value is nowhere in the data or the facts: ``unknown``;
* the value is there, but the meaning is not certain: ``unchecked``.

The meaning is read with the fixed patterns below; what no pattern reads for certain is ``unchecked``. A target ("raise the buffer to
21 days"), a need, a condition ("if the delay is 12 days"), a possibility or a negative is not called wrong, with two exceptions that
are plain: "could run out in 3 days" when 3 is the number of days short, and "will not last more than 3 days". The plan's words are not changed: the result repeats them in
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
_BETWEEN = r'(?:(?:additional|extra|more|full|further|whole|spare|consecutive|calendar|short|long|lost|unmet|missed|missing)\s+)?'
_UNIT = re.compile(rf"(?P<gap>\s*-?\s*){_BETWEEN}(?P<unit>%|percent(?:age\s+points?)?\b|per\s+cent\b|(?:business|working|trading)\s+days?\b|days?\b|weeks?\b|months?\b|years?\b|hours?\b|minutes?\b|quarters?\b"
                   r"|US\s+dollars?\b|dollars?\b|euros?\b|pounds?\b|rupees?\b|(?-i:[A-Z]{3})\b|[€£¥₹](?!\d))(?P<worth>['’](?:s\b)?)?", re.I)
_NUMBER = re.compile(rf'(?P<money>[$€£¥₹]\s?|\b(?:USD|EUR|GBP|INR)\s)?(?P<sign>(?<![\w)])[+\-−–])?(?P<digits>(?<![\w.]){_DIGITS})(?P<big>\s?(?:k|m|bn)\b|\s+(?:thousand|million|billion)\b)?|\b(?P<word>{_WORD})\b', re.I)
_A_WEEK = re.compile(r'\b(?:in|within|for|only|after|lasts?)\s+(?:(?:about|less\s+than|under|just|only)\s+)?(?P<one>a\s+(?:single\s+)?(?P<unit>day|week))\b(?!\s*-)', re.I)
_VAGUE = re.compile(r'\b(?:half|halv(?:e|es|ed|ing)|twice|doubl(?:e|es|ed|ing)(?![\s-]*check)|tripl(?:e|es|ed|ing)|(?:a|one|two|three)[\s-](?:third|quarter|fifth)s?\s+of|two-thirds|three-quarters|(?:by|to)\s+(?:a|one)\s+(?:third|quarter|half)|dozens|hundreds|thousands)\b', re.I)
# Not a statement about anything: "24/7", the "2." of a list, "step 2".
_NOT_A_FIGURE = re.compile(r'\b24\s*/\s*7\b|\A\s*\d{1,2}[.)]\s|\b(?:step|phase|option|stage|tier|priority|level|action|item|part)\s+(?:\d{1,2}|one|two|three|four)\b|\b(?:the|these|both|our)\s+two\s+(?:suppliers|options|offers|choices)\b|\bthe\s+two\s+(?:dates|rows)\b|\bcovid-19\b|\biso\s+\d+\b|\bzero\b', re.I)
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
        self.price_unit = next((metric['unit'] for metric in metrics if metric['name'].casefold() in NAMES['price']), '')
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
                self.labels.append((label(metric['name']).casefold(), kind, values, metric['unit'], said))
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
        if self.pack == 'supply_chain':                        # plain sums of two figures: recognised as the user's, never as right
            lead, delay, stock, sales = (certain[role][1][-1] if role in certain else None for role in ('lead', 'delay', 'stock', 'sales'))
            if None not in (lead, delay):
                self.items.append(_Known(lead + delay, 'day', ''))
            if None not in (stock, sales) and certain['stock'][0] == 'day' and certain['sales'][0] == 'rate':
                self.items.append(_Known(stock * sales, 'count', ''))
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
#
# The patterns look inside one clause, unless they are marked wide, and allow only listed words between the number and what it
# measures: "24 days and stock lasts" must not read as 24 days of stock.

_FILL = r'(?:(?:a|an|the|only|just|about|approximately|approx\.?|roughly|around|nearly|almost|another|at|least|most|more|than|less|fewer|over|under|up|to|full|total|of|estimated|mere|some|exactly|currently|now|also|still|be|is|are|was|will|would|can|could|by|merely|maximum|its|our|your|further|additional|expected|likely|remaining|current|approximate|next|as|little|few|soon)\s+){0,6}'
_LINK = r'(?:(?:of|for|by|is|are|was|be|will|would|to|at|lasting|lasts?|totals?|totall?ing|equals?|equal|only|just|about|approximately|roughly|around|nearly|almost|up|least|more|less|than|over|under|a|an|the|full|total|next|now|=)\s+){0,5}'
_IS = r'(?:(?:of|is|are|was|be|will|would|at|for|only|just|about|approximately|roughly|around|nearly|almost|least|more|less|than|over|under|a|an|the|full|total|now|=)\s+){0,5}'
_GAP = r'[^~#;,]{0,40}?'
_STOCK = r'(?:stocks?|inventor(?:y|ies)|suppl(?:y|ies)|reserves?|provisions|stockpiles?)'
_STOCKS = rf'(?:(?:of|worth|the|our|its|a|current|available|existing|remaining|usable|total|safety|reserve|buffer|spare|extra|full|operational)\s+){{0,4}}{_STOCK}\b(?!\s+(?:chain|disrupt\w*|gaps?|shortfalls?|shortages?|stock-?outs?|buffer|cushion|surplus|price))'
_OUT = rf'(?:r[ua]n(?:s|ning)?\s+(?:out|dry|short)|deplet\w+|exhaust\w*|us(?:e|es|ed|ing)\s+up|stock[\s-]?outs?|out\s+of\s+{_STOCK}|(?:be|is|are)\s+(?:gone|empty)|(?:drop|fall|go|get|hit|reach)\w*\s+(?:to\s+)?zero|zero\s+stock)'
_NONE = rf'(?:without\s+(?:any\s+)?{_STOCK}|(?:with\s+)?no\s+{_STOCK}|out\s+of\s+{_STOCK})'
_LACKS = r'(?:gaps?|shortfalls?|shortages?|stock[\s-]?outs?|deficits?)'
_LACK_WORDS = r'(?:(?:of|the|our|a|an|stock|supply|supplies|inventory|delivery|demand|unit|total|potential|critical|projected|expected|estimated|possible|likely|serious|significant|dangerous|temporary|coverage|unmet|remaining|current)\s+){0,4}'
_SHORT = r'short\b(?!\s*-?\s*(?:term|list|notice|of\s+the))'
_SPARE = r'(?:buffer|cushion|margin|surplus|to\s+spare|spare|headroom|leeway)'
_SPARE_WORDS = r'(?:(?:of|the|our|a|an|stock|supply|supplies|inventory|safety|time|remaining|total|comfortable|full)\s+){0,3}'
_COMING = (r'(?:(?:the|its|our|any|their|a|an)\s+)?(?:(?:next|new|current|delayed|late|expected|first|normal|scheduled|incoming|replacement|back-?up|supplier[\'’]?s?)\s+)*'
           r'(?:deliver\w*|shipments?|arriv\w*|orders?|replenish\w*|resuppl\w*|goods|restock\w*|supplies\s+(?:arriv|com)\w+|supplier\b)')
_DISRUPTION = r'(?:disruptions?|outage|blockade|crisis|interruption)'
_THE_END = rf'(?:(?:the|its|a|an)\s+)?(?:(?:end|expected|estimated)\s+(?:of\s+)?(?:the\s+|a\s+)?)*(?:~\s+)?{_DISRUPTION}'
_LATER = r'(?:before|ahead\s+of|prior\s+to|short\s+of|earlier\s+than)'
_WAIT = r'(?:deliver(?:s|y|ed|ies|ing)?|arriv\w+|lead[\s-]?times?|shipments?|shipping|transit|waiting\s+time|wait\s+(?:is|of)|replenish\w*)'
_RUNS = rf'(?:(?:the\s+|our\s+|we\s+|a\s+|any\s+|its\s+)*(?:(?:{_STOCKS}|we|it)\s+)?(?:(?:will|would|can|could|are|is|actually|potential|possible|first|serious)\s+)*(?:{_OUT}|{_LACKS}))'


def _patterns(*lines):
    return [(line[0], re.compile(line[1]), len(line) > 2) for line in lines]


_WIDE = True
_AROUND = (
    # time until the stock is gone, before anything reads "3 days before a stockout" as three days without stock
    ('spare', rf'(?:deliver\w*|arriv\w*)[^#;]{{0,60}}?#\s+before\s+{_RUNS}', _WIDE),
    ('stock', rf'#\s+(?:left\s+|remain\w*\s+|away\s+|more\s+|window\s+)?(?:until|till|before|from|to)\s+{_RUNS}'),
    ('stock', rf'(?:{_OUT}|{_LACKS}){_GAP}#\s+(?:away|from\s+(?:now|today))\b'),
    ('stock', rf'\b(?:in|within|after)\s+{_FILL}#,?\s+(?:the\s+|our\s+)?(?:{_STOCKS}|we|(?:the\s+)?(?:warehouse|shelves|depots?))\s+[^#~;,]{{0,25}}?(?:{_OUT}|empty)', _WIDE),
    ('either', rf'(?:{_OUT})\s+{_FILL}(?:in|within|after)\s+{_FILL}#\s+{_LATER}'),          # "in 3 days before the delivery" can mean both
    ('stock', rf'(?:{_OUT}|{_LACKS})\s+(?:(?:the\s+|our\s+|all\s+)?{_STOCK}\s+)?{_FILL}(?:(?:begin|start|occur|happen|hit|come)\w*\s+)?(?:in|within|after|by\s+day|on\s+day)\s+{_FILL}#'),
    ('short', rf'(?:{_NONE})\s+for\s+{_FILL}#'),
    # days without stock
    ('short', rf'(?:{_OUT})[^#;]{{0,60}}#\s+(?:too\s+)?(?:{_LATER}\s+(?:{_COMING}|{_THE_END})|early\b|soon\b)', _WIDE),
    ('short', rf'#\s+{_LATER}\s+(?:{_COMING}|{_THE_END})[^#;]{{0,60}}(?:{_OUT})', _WIDE),
    ('short', rf'\b{_STOCK}\b{_GAP}\b(?:until|till)\s+{_FILL}#\s+{_LATER}\s+(?:{_COMING}|{_THE_END})'),
    ('short', rf'(?:deliver\w*|arriv\w*|ends?|{_DISRUPTION}|~){_GAP}#\s+(?:after|later\s+than)\s+{_RUNS}'),
    ('short', rf'#\s+(?:after|later\s+than)\s+{_RUNS}[^#;]{{0,40}}(?:deliver\w*|arriv\w*)', _WIDE),
    ('short', rf'(?:deliver\w*|arriv\w*|shipment|order){_GAP}#\s+too\s+late'),
    ('short', rf'\boutlasts?\s+{_STOCKS}\s+by\s+{_FILL}#'), ('spare', rf'\b{_STOCK}{_GAP}\boutlasts?\b{_GAP}\bby\s+{_FILL}#'),
    ('spare', rf'\b{_STOCK}\b[^#;,]{{0,40}}#\s+(?:longer|more)\s+than\s+(?:{_COMING}|{_THE_END})'), ('short', rf'#\s+longer\s+than\s+{_STOCKS}'),
    ('short', rf'\bmiss\w*\s+{_STOCKS}\s+by\s+{_FILL}#'),
    ('short', rf'\b(?:miss(?:es|ing|ed)?|los(?:e|es|ing|t)|unmet|cannot\s+be\s+met)\b[^#;,]*\b(?:over|for)\s+{_FILL}#'),
    ('short', rf'#\s+{_LACK_WORDS}{_LACKS}'), ('short', rf'#\s+(?:too\s+)?(?:{_SHORT}|{_NONE})'), ('short', rf'#\s+of\s+(?:unmet|lost|missed)\b'),
    ('short', rf'\b(?:{_LACKS}|{_SHORT})\s+(?:(?:in|of)\s+{_STOCK}\s+)?{_LINK}#'), ('short', rf'{_LACKS}\s*\(\s*{_LINK}#'),
    # days to spare
    ('spare', rf'#\s+(?:(?:beyond|after|past)\s+(?:{_THE_END}|{_COMING})|longer\s+than\s+{_THE_END})'),
    ('spare', rf'#\s+{_SPARE_WORDS}{_SPARE}'), ('spare', rf'{_SPARE}\s+(?:of\s+{_STOCK}\s+)?{_LINK}#'), ('spare', rf'{_SPARE}\s*\(\s*{_LINK}#'),
    ('spare', rf'#\s+(?:worth\s+)?(?:of\s+)?(?:{_STOCK}\s+)?(?:(?:still|will|would|is|are|be)\s+)*(?:left|remain\w*|available|on\s+hand)\s+(?:when|after|upon|once|on\s+arrival|by\s+the\s+time|at\s+(?:the\s+)?(?:deliver|arriv))', _WIDE),
    ('spare', rf'\b(?:after|when|once|upon|following|by\s+the\s+time)\b[^#;]*#\s+(?:worth\s+)?of\s+{_STOCK}\s+(?:will\s+|would\s+|still\s+)*(?:remain|be\s+left|left|are\s+left|is\s+left)', _WIDE),
    ('spare', rf'(?:deliver\w*|arriv\w*|shipment)\b[^#;,]{{0,40}}?\bwith\s+{_FILL}#\s+(?:worth\s+)?of\s+{_STOCK}'), ('spare', rf'(?:deliver\w*|arriv\w*|shipment)\s+{_GAP}\bwith\s+{_FILL}#(?!\s+(?:lead|deliver))'),
    ('spare', rf'\bleav(?:es|ing|e)\s+(?:us\s+)?(?:with\s+)?{_FILL}#\s+(?:worth\s+)?of\s+{_STOCK}'))
_HOLDS_OUT = rf'(?:lasts?|lasting|covers?|holds?|suffices?|sufficient|enough|sustains?|supports?)\s+(?:operations\s+|demand\s+|sales\s+|us\s+)?'
_OF_STOCK = (
    ('stock', rf'\b{_STOCK}\b{_GAP}\b{_HOLDS_OUT}(?:for\s+)?{_LINK}#'), ('stock', rf'#\s+(?:worth\s+)?{_STOCKS}'),
    ('stock', rf'\b{_STOCK}(?:\s+(?:on\s+hand|levels?|cover(?:age)?|position|available|left|remaining|reserve))?\s*\(\s*{_LINK}#'), ('stock', rf'\b{_STOCK}(?:\s+on\s+hand)?\s*:\s*{_LINK}#', _WIDE),
    ('stock', rf'\b{_STOCK}(?:\s+(?:on\s+hand|levels?|cover(?:age)?|position|available|left|remaining|reserve))?\s+{_IS}#(?!\s+(?:late|{_LATER}|faster|slower|longer))'),
    ('stock', rf'\b{_STOCK}\b{_GAP}\b(?:until|till|to|on|by)\s+day\s+#'))
_DAYS = {'supply_chain': _patterns(
    ('change', rf'\b(?:reduc|increas|improv|shorten|extend|cut|lower|sav|lengthen)\w*\s[^~#;,]{{0,60}}\bby\s+{_FILL}#'), ('wait?', r'#\s+(?:that\s+(?:is|are)\s+)?(?:needed|required)\b'), *_AROUND,
    ('faster', r'#\s+(?:faster|sooner|quicker|earlier|shorter|less)\b'), ('faster', rf'(?:faster|sooner|quicker|shorter|earlier|sav(?:es|ing|e))\s+(?:us\s+)?{_LINK}#'), ('slower', r'#\s+(?:slower|longer|later)\b'), ('slower', rf'(?:slower|longer|later)\s+by\s+{_FILL}#'),
    ('delay', r'#\s+(?:supplier\s+|delivery\s+|shipping\s+|shipment\s+)?(?:late\b|delay\w*|behind\b|overdue|slippage|slip\b)'), ('delay', rf'\b(?:delay(?:s|ed)?|late|slipp\w*|slips?|overdue)\s+(?:(?:of|from|by|in)\s+(?:the\s+|our\s+)?(?:current\s+|existing\s+)?(?:supplier|deliver\w*)\s+)?(?:by\s+)?{_IS}#(?!\s+(?:to|before|until|without))'),
    ('delay', rf'\bdelay\w*\s*[(:]\s*#', _WIDE), ('delay', rf'\bdelay\w*\s+(?:has\s+)?(?:adds?|added|adding)\s+{_FILL}#'), ('delay', rf'\b(?:delay\w*|push\w*)\s+(?:the\s+|our\s+)?(?:delivery|shipment|order)\s+(?:back\s+)?by\s+{_FILL}#'),
    ('wait', r'#\s+(?:that\s+)?(?:we|you)\s+(?:must|have\s+to|will|need\s+to)\s+wait'),
    ('wait', rf'#\s+(?:(?:total|normal|usual|standard|current|supplier|long)\s+)?(?:{_WAIT}|wait\b|turnaround|to\s+(?:deliver|arrive|receive))'),
    *_OF_STOCK,
    ('wait', rf'\b{_WAIT}{_GAP}\b(?:in|within|is|are|of|to|at|takes?|taking|after|for|by|be|reach(?:es)?|on\s+day|=)\s+{_FILL}#'), ('wait', rf'\b(?:supplier|vendor|order|it|which|goods)\b{_GAP}\b(?:takes?|taking|needs?|needing|requires?|requiring)\s+{_FILL}#'),
    ('wait', rf'\bdeliver\w*\s+{_LINK}#'), ('wait', rf'\b(?:supplier|{_WAIT})\s*[(:]\s*{_LINK}#', _WIDE), ('wait?', rf'\b(?:takes?|taking|needs?)\s+{_FILL}#')),
    'defense': _patterns(('disruption?', r'#\s+(?:that\s+(?:is|are)\s+)?(?:needed|required)\b'), *_AROUND,
    ('disruption', rf'#\s+(?:long\s+)?(?:(?:of|for)\s+)?(?:the\s+|a\s+)?(?:\w+\s+)?{_DISRUPTION}\b(?!\s+(?:exercise|plan|risk))'), *_OF_STOCK[:1], ('disruption', rf'{_DISRUPTION}{_GAP}\b(?:lasts?|lasting|of|is|for|takes?|continues?|be|duration)\s+{_FILL}#'), ('disruption', rf'{_DISRUPTION}(?:\s+\w+)?\s*[(:]\s*{_LINK}#', _WIDE),
    ('disruption', r'~\s+of\s+the\s+(?:full\s+)?#'), *_OF_STOCK[1:])}
_LOST = r'(?:unmet|lost|missed|unfulfilled|unserved)'
_UNITS = _patterns(
    ('sales', rf'(?:daily\s+(?:sales|demand)|(?:sales|demand)\s+(?:per|a)\s+day)\s+{_LINK}#'), ('sales', r'#\s+(?:of\s+|in\s+)?daily\s+(?:sales|demand)'),
    ('missed', rf'{_LACKS}\s+(?:will\s+|would\s+)?(?:costs?|means?|leads?\s+to)\s+{_LINK}#'), ('missed', rf'\b(?:{_LACKS}|{_SHORT})\s+{_LINK}#'), ('missed', rf'{_LACKS}\s*\(\s*{_LINK}#'),
    ('missed', rf'#\s+(?:of\s+)?{_LACK_WORDS}(?:{_LACKS}|{_SHORT}|{_LOST}|backlog)'), ('missed', rf'#\s+(?:of\s+(?:demand|sales)\s+)?(?:(?:will|would|could|may|might)\s+)?(?:be\s+|go\s+)?(?:{_LOST}|cannot|can\s?not|can[\'’]t)'),
    ('missed', rf'\b(?:los(?:e|es|ing|s|t)|miss(?:es|ing|ed)?|{_LOST}|unable\s+to\s+(?:meet|serve|fulfil\w*)|(?:cannot|can\s?not|can[\'’]t|not)\s+(?:meet|serve|fulfil\w*))\s+(?:(?:demand|sales)\s+)?(?:for\s+)?{_LINK}#'), ('missed?', r'#\s+of\s+(?:demand|sales)'))
_COST = r'(?:costs?|expens\w+|pric(?:e|es|ing)|spend\w*)'
_PERCENTS = _patterns(
    ('cheaper', rf'#\s+(?:(?:cost|price)\s+)?(?:(?:cheaper|less|lower)(?!\s+than\s+(?:a|an|the\s+(?:cost|loss|value|price)|losing|any|~)\b)|savings?|cost\s+(?:reduction|savings?|cut)|reduction|discount)'), ('cheaper', rf'\bsav(?:es|ing|ings|e)\s+(?:us\s+)?(?:up\s+to\s+)?(?:of\s+)?#'), ('cheaper', rf'\b(?:reduc|cut|lower|decreas|shrink|trim)\w*\s+{_GAP}{_COST}{_GAP}\bby\s+{_FILL}#'),
    ('cheaper', rf'\b{_COST}\s+(?:(?:would|will|could|to)\s+)?(?:fall|drop|decreas|declin|go\s+down|shrink)\w*\s+(?:by\s+)?{_FILL}#'), ('cheaper', rf'\b{_COST}\s+(?:savings?|reductions?|cuts?|decreases?)\s+{_LINK}#'),
    ('extra', r'#\s+(?:(?:in|of|the|a|cost|price)\s+){0,2}(?:more|higher|extra|additional|premium|surcharge|mark-?up|costlier|pricier|increase|expensive|up)\b'), ('extra', rf'\b(?:premium|surcharge|mark-?up|{_COST}\s+(?:increase|rise|difference))\s+{_LINK}#'),
    ('extra', rf'\b(?:increas|rais)\w*\s+{_GAP}{_COST}{_GAP}\bby\s+{_FILL}#'), ('extra', rf'\b{_COST}\s+(?:(?:would|will|could|to|is|are|be|go|goes)\s+)*(?:ris\w+|increas\w*|up|grow\w*|higher)\s+(?:by\s+)?{_FILL}#'), ('extra', rf'\b(?:extra|higher|additional|added|increased)\s+{_COST}\s*\(?\s*{_LINK}#'),
    ('extra?', rf'\b{_COST}\b{_GAP}#'), ('extra?', rf'#\s+(?:\w+\s+){{0,2}}?{_COST}'))

_CURRENT = r'(?:current|existing|present|original|primary|main|regular|usual|normal|late|delayed|our)\s+(?:supplier|vendor|source)|current\s+(?:delivery|shipment|order)\b'
_BACKUP = r'\bback-?\s?up\b|(?:alternative|alternate|secondary|second|new|other|replacement)\s+(?:supplier|vendor|source)|\bswitch(?:ing)?\b'
_OTHERS = r'(?:third|another|additional|more|fourth)[\s-]+(?:\w+\s+)?(?:supplier|vendor|source|party)'
_ANY = rf'(?:{_CURRENT}|{_OTHERS}|{_BACKUP})'
_WHO = re.compile(rf'(?P<current>{_CURRENT})|(?P<other>{_OTHERS})|(?P<backup>{_BACKUP})')
_ACROSS = re.compile(rf'switch\w*\s+(?:away\s+)?from\s+(?:the\s+|our\s+)?(?:{_CURRENT})')
_NO_SWITCH = re.compile(r'\b(?:(?:not|without|fail\w*\s+to|delay\w*|postpon\w*|before|until|unless\s+we)\s+(?:the\s+|a\s+)?switch\w*|failed\s+switch)')
# "The backup supplier leaves a 3-day gap": only such words put a gap or a buffer on one supplier.
_BLAME = re.compile(r'(?:(?P<backup>\bback-?\s?up(?:\s+supplier)?)|(?P<current>\bcurrent\s+supplier))(?:[’\']s)?(?:\s+(?:delay|delivery|shipment|lead\s+time|order))?\s+(?:(?:still|only|also|will|would)\s+)*'
                    r'(?:leaves?|leaving|gives?|has|means|creates?|causes?|results?\s+in|provides?|offers?|ensures?|(?:arrives?|delivers?|comes?)(?:\s+with)?|(?:gap|shortfall|shortage|buffer|surplus)\s+(?:is|of))\s+(?:us\s+)?(?:with\s+)?(?:(?:a|an|just|only|the)\s+)*(?:(?:gap|shortfall|shortage|buffer|cushion|margin|surplus)\s+of\s+)?#')
_COSTS_US = re.compile(r'\bsupplier\s+(?:(?:still|only|also|will|would|could)\s+)*(?:leaves?|loses?|miss(?:es)?|causes?|results?\s+in|means|creates?|costs?\s+us)\b[^#;,]*#')
_STOP = re.compile(rf'[;,:]|\s[—–-]\s|\b(?:but|while|whereas|although|though|because|since|when|if|unless|which|exceeds?|against)\b|\band\b(?=\s+(?:(?:the|our|its|it|we|this|current|then|a|an)\s+)*(?:[\w\'’]+\s+){{0,1}}(?:{_STOCK}|deliver\w*|supplier|disruption|prices?|volume|demand|needs?|takes?|lasts?|costs?|runs?|we|it)\b)')
_INSTEAD = re.compile(rf'(?:instead\s+of|versus|vs\.?|compared\s+(?:to|with)|rather\s+than|against|down\s+from|up\s+from)\s+(?:the\s+)?(?:(?:{_CURRENT}|{_BACKUP}|normal|usual|original|planned)\S*\s+)?{_FILL}#')

_TARGET = (r'(?:increase|raise|boost|extend|expand|reduce|cut|lower|decrease|shorten|set|target|aim|limit|cap|add|order|allocate|reserve|ration|stretch|negotiate|speed|bring|move|adjust|grow|request|push|stockpile|plan|sell|buy|stop|exit|trim|hedge|use'
           r'|share|send|give|release|transfer|donate|offer|lend|return|review|wait|act|decide|procure|purchase|obtain|acquire|arrange|source|stock\s+up|replenish|import|deliver|make|place|agree|ask|restock|save|test|simulate|assess|evaluate|calculate|analy[sz]e)')
_HOLD = r'(?:maintain|keep|ensure|secure|hold|build|establish|provide|achieve|have|get|create|prepare|guarantee|find|seek|consider)'
_ABOUT = r'(?:avoid\w*|prevent\w*|clos(?:e|ing)|bridg\w+|cover(?:ing)?|fill\w*|offset\w*|mitigat\w+|eliminat\w+|absorb\w*|handl\w+|address\w*|despite|given|due|as|before|accept\w*|account\w*|the|this|that|its|our|their|\w+[\'’]s)'
_STARTS = r'(?:\A\W*(?:(?:\w+ly|then|also|please)\s+)*|\b(?:to|and|should|must|or|then)\s+(?:\w+ly\s+)?)'
_GOVERNS = re.compile(rf'(?P<target>{_STARTS}{_TARGET}\b)|(?P<hold>{_STARTS}{_HOLD}\b)|(?P<about>\b{_ABOUT}\b)')
_SO_THAT = re.compile(rf'\b(?:to|by|of|at|for|up\s+to|at\s+least)\s+{_FILL}#')
_NEED = re.compile(r'\b(?:need\w*|requir\w+|request\w*|want\w*|ask\w*|must|should|has\s+to|have\s+to|had\s+to|ought\s+to|goal|aim\w*|target\w*|so\s+that|(?:add|buy|order|procur|obtain|acquir|purchas|sourc|secur|stock|hold|keep|build)ing)\b[^#]*#')
_MORE = re.compile(r'\b(?:additional|extra|another|further|more)\s+#|#\s+(?:worth\s+)?of\s+(?:additional|extra|more)\b')
_NOT = re.compile(r"\b(?:not|never|no\s+longer|nor|neither|cannot|unlikely|no|fails?\s+to|failed\s+to)\b|n[’']t\b")
_NOT_A_NOT = re.compile(rf'(?:cannot|can\s?not|can[’\']t|not|unable\s+to)\s+(?:be\s+)?(?:meet|met|serve\w*|fulfil\w*)|{_NONE}|not\s+only|if\s+(?:we|you)\s+do\s+not\s+\w+|(?:we|you)\s+cannot\s+\w+|(?:not|fails?\s+to|failed\s+to)\s+(?:switch\w*|act|order|deliver\w*|arrive)|no\s+(?:action|change)')
_IF = re.compile(r'\b(?:if|unless|suppose|supposing|assuming|in\s+case|should\s+the|scenario|in\s+the\s+event)\b')
_SAME_AS_NOW = re.compile(r'\b(?:do\s+(?:nothing|not)|don[’\']t|no\s+(?:action|change)|nothing\s+(?:changes|is\s+done)|stay\w*|remain\w*|continue\w*|switch\w*|keep\w*|rel(?:y|ying))\b')
_MAYBE = re.compile(r'\b(?:could|may|might|would|possibl[ey]|potential(?:ly)?|perhaps|risk\w*|threat\w*|further|beyond|imagine|worst)\b')
_ROUGH = re.compile(r'\b(?:about|approximately|approx\.?|roughly|around|nearly|almost|circa|some|estimated|just\s+(?:over|under))\s+(?:a\s+|the\s+)?#')
_BOUND = re.compile(r'\b(?:(?P<more>more\s+than|over|at\s+least|exceed(?:s|ing)?|above|longer\s+than|greater\s+than|beyond)|(?P<less>less\s+than|under|fewer\s+than|at\s+most|up\s+to|no\s+more\s+than|below|no\s+longer\s+than))\s+(?:the\s+|a\s+)?#')
_RANGE = re.compile(r'(?:~\s*(?:-|–|—|to|or)\s*#|#\s*(?:-|–|—|to|or)\s*~|between\s+(?:~\s+and\s+#|#\s+and\s+~))')
_FROM_TO = re.compile(r'(?:from\s+(?P<a>[#~])\s+(?:down\s+|up\s+)?to\s+(?:just\s+|only\s+)?(?P<b>[#~])|between\s+(?P<c>[#~])\s+and\s+(?P<d>[#~]))')
_NORMALLY = re.compile(r'\b(?:normal(?:ly)?|usual(?:ly)?|standard|typical(?:ly)?|original(?:ly)?|planned|regular(?:ly)?|promised|agreed)\b')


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


def _claims(masked, clause, number, data, before):
    """Everything the patterns read into the number, the surest first. ``before`` is the claim of the number in front of it."""
    who, sure = _who(masked) if data.pack == 'supply_chain' else ('', True)
    if before and before.means in ('short', 'spare') and _INSTEAD.search(masked):
        return [_Claim(before.means, None, False)]
    if before and before.means == 'wait' and _INSTEAD.search(masked):
        named = re.search(rf'{_ANY}\S*\s+{_FILL}#|#\s+(?:for|from|by|with)\s+(?:the\s+|our\s+)?{_ANY}', masked)
        return [_Claim('wait', who if named else before.who if _NORMALLY.search(clause[:clause.index('#')]) else {'current': 'backup', 'backup': 'current'}.get(before.who), False)]
    kinds = []
    if data.pack in _DAYS:
        kinds = [_DAYS[data.pack]] * (number.kind in ('day', '')) + [_UNITS] * (number.kind in ('count', '')) + [_PERCENTS] * (number.kind == 'percent' and data.pack == 'supply_chain')
    return [_Claim(means, who, sure) for lines in kinds for means, words, wide in lines if words.search(masked if wide else clause)]


def _planned(masked, clause, number):
    """Whether the words before the number ask for something, set a target, name a condition or say "not", instead of stating what is."""
    head = clause[:clause.index('#')]
    governs = [match.lastgroup for match in _GOVERNS.finditer(head)]
    # "Increase stock to cover the 3-day gap" names a fact; "increase the buffer to 3 days" sets a target.
    named = re.search(r'\b(?:the|this|that|its|our|their)\s+(?:\w+\s+)?#', clause)
    target = 'target' in governs and (governs[-1] == 'target' or bool(_SO_THAT.search(clause)) and not named and governs[-1] != 'hold')
    # "not enough for the 30-day disruption" says nothing against the 30 days; "will not last 24 days" does.
    negative = bool(_NOT.search(_NOT_A_NOT.sub(' ', head))) and (not number.measure or bool(re.search(r'\b(?:not|no)\s+(?:(?:a|an)\s+)?#', clause)))
    if condition := _IF.search(masked):
        inside = condition.start() < masked.index('#') and not re.search(r'[,;]|\bthen\b', masked[condition.end():masked.index('#')])
        condition = inside or not _SAME_AS_NOW.search(masked)
    wished = bool(governs) and governs[-1] == 'hold' or bool(_NEED.search(clause)) or bool(_MORE.search(masked)) or number.more
    return target, negative, bool(condition), wished


def _left(means, data):
    """{who: (days, fact)}: the days without stock, or to spare, of each supplier. Below zero means it is the other way round."""
    return {who: (-value if means == 'short' else value, text) for who, (value, text) in data.truth.get('left', {}).items()}


def _truths_of(claim, data):
    """[(value, text)] the number could truthfully be, for what the sentence says it is."""
    truth, means, who = data.truth, claim.means.rstrip('?'), claim.who
    if means in ('stock', 'disruption', 'sales'):
        return list(truth.get(means, {}).values())
    if means in ('short', 'spare'):
        sided = list(_left(means, data).values())
        return [item for item in sided if item[0] > 0] or sided
    if means == 'missed':
        return list(truth.get('missed', {}).values()) or [(Decimal(-1), text) for _, text in truth.get('left', {}).values()]
    if means in ('delay', 'extra'):
        return list(truth.get(means, {}).values()) if who in (None, {'delay': 'current', 'extra': 'backup'}[means]) else []
    if means == 'wait':
        return [truth['wait'][who]] if who in truth.get('wait', {}) else []
    return []


def _verdict(number, masked, claims, data):
    """(kind or '', the correct facts) for one number whose meaning may be known."""
    known, clause, value = data.has(number), _clause(masked), number.value
    otherwise = (UNSURE if known else UNKNOWN), []
    if not claims:
        return otherwise
    claim, means = claims[0], claims[0].means
    if means == 'either':
        return UNSURE, []
    target, negative, condition, wished = _planned(masked, clause, number)
    if means.startswith('missed') and re.search(r'#[^;,]*\b(?:every|each|per|a)\s+day\b', masked):
        return UNSURE, []                                      # the units lost in all are not lost every day
    if means in ('faster', 'slower', 'change'):
        return _difference(claim, value, masked, data, target or negative or condition) or otherwise
    if means == 'cheaper':
        truth = data.truth.get('extra', {}).get('backup')
        stated = re.search(rf'{_BACKUP}', masked) and claim.who != 'current' and re.search(rf'\b{_COST}|cheaper|\bsav', masked)
        return (WRONG, [truth[1]]) if truth and truth[0] > 0 and stated and not (target or negative or condition or _MAYBE.search(clause)) else otherwise
    if means == 'extra' and claim.who == 'current' and claim.sure and 'extra' in data.truth and not (target or negative or condition) and re.search(rf'supplier\s+(?:is|costs?|charges)\s+{_LINK}#', clause):
        return WRONG, [data.truth['extra']['backup'][1]]
    if means == 'wait':
        waits, lead = data.truth.get('wait', {}), data.truth.get('lead', {}).get('current')
        if claim.who == 'current' and lead and value == lead[0] and value != waits.get('current', lead)[0] or claim.who is None and lead and value == lead[0]:
            return ('', []) if _NORMALLY.search(clause) and not negative and not target else otherwise
        if claim.who == 'current' and _NORMALLY.search(clause) and value == waits.get('current', (None,))[0] and not re.search(r'\b(?:now|means?|due|because|instead|total|with|late|delay\w*|regular|usual\s+supplier)\b', masked):
            return UNSURE, []                                  # its time now, said to be the normal one
        if claim.who is None:
            if _NORMALLY.search(clause) and lead and value != lead[0] and not re.search(r'\b(?:now|due|because|instead|delay\w*)\b', masked):
                return UNSURE, []
            if value == waits.get('current', (None,))[0]:
                return '', []
            if known:
                return UNSURE, []
            claim = claim._replace(who='current')
    truth = _truths_of(claim, data)
    if not truth:
        return otherwise
    bound = _BOUND.search(masked)
    if any(value == true for true, _ in (*truth, *(_left(means, data).values() if means in ('short', 'spare') else ()))):
        blamed = means in ('short', 'spare') and not _NO_SWITCH.search(masked) and _BLAME.search(masked)
        if blamed and (side := _left(means, data).get(blamed.lastgroup)) and side[0] != value and not negative:
            return WRONG, [side[1]]
        sides = {who: item[0] for who, item in (data.truth.get('missed', {}) if means.startswith('missed') else _left(means, data) if means in ('short', 'spare') else {}).items()}
        named = {match.lastgroup for match in _WHO.finditer(_ACROSS.sub('backup', masked))}
        only = named.pop() if len(named) == 1 else claim.who if claim.sure else None
        if not negative and len(set(sides.values())) == 2 and min(sides.values()) > 0 and sides.get(only, value) != value:
            return UNSURE, []                                  # it is the other supplier's number
        if means.startswith('missed') and not negative and only in data.truth.get('left', {}) and only not in sides and _COSTS_US.search(masked):
            return UNSURE, []
        loose = bound and not re.search(r'at\s+least|at\s+most|up\s+to|\bthe\s+#|\bbeyond' + r'|over\s+#' * (means == 'short'), bound[0])
        return otherwise if target or negative or loose else ('', [])
    if negative and means == 'stock' and bound and bound['more'] and all(true > value for true, _ in truth) and not (target or condition):
        return WRONG, [text for _, text in truth]              # "won't last more than 3 days"
    if bound and not negative and all(true > value if bound['more'] else true < value for true, _ in truth):
        return otherwise                                       # "more than 20 days" is true for 21, but 20 is not a figure of the user
    if number.more and any(value == true for true, _ in _left('short', data).values()):
        return '', []                                          # "we need 3 more days of stock"
    if means.endswith('?') or target or negative or condition or wished or _RANGE.search(masked):
        return otherwise
    if means in ('delay', 'disruption') and not re.search(r'\b(?:the|this|our)\s+(?:\w+\s+)?#', clause) and (bound or re.search(r'\b(?:would|could|can|may|might|any|even|is\s+a)\b', clause)):
        return otherwise                                       # "a delay of 6 days would ...": a case, not the delay there is
    if any(abs(value - true) <= abs(true) * Decimal('.15') for true, _ in truth) and _ROUGH.search(masked):
        return UNSURE, []
    short = [true for true, _ in _left('short', data).values() if true > 0]
    if _MAYBE.search(clause[:clause.index('#')]) and not (means == 'stock' and value in short):
        return otherwise                                       # what could happen is not checked, except the days short read as the days left
    if any(value == true for other in claims[1:] if other.means != means for true, _ in _truths_of(other, data)):
        return UNSURE, []                                      # another reading of the same words fits
    if means == 'spare' and value in [true for true, _ in data.truth.get('stock', {}).values()] or means == 'delay' and re.search(r'#\s+(?:delivery|shipping)', clause):
        return UNSURE, []                                      # all the stock can be called a buffer, and the whole wait a delay
    if means in ('stock', 'wait', 'disruption') and re.search(r'\bthe\s+(?:last|first|final|remaining)\s+#|\bbetween\s+#|#\s+between\b|#\s+(?:before|beyond|past|after|behind|ahead|above|below|more|longer|less|fewer|short|over|under|too|later|earlier)\b', masked):
        return UNSURE, []                                      # "lasts 8 days beyond ...": a difference that no pattern knew
    if means == 'stock' and re.search(rf'#\s+(?:worth\s+)?of\s+{_STOCK}\s+(?:left|remain\w*|available|still)', masked) and value in [true for true, _ in _left('spare', data).values()]:
        return UNSURE, []
    if means == 'stock' and re.search(r'\breserves?\b', clause) and value in [true for true, _ in _left('spare', data).values()]:
        return UNSURE, []
    if means == 'wait' and not claim.sure and any(value == item[0] for item in data.truth.get('wait', {}).values()):
        return UNSURE, []                                      # it fits the other supplier, and the sentence names both
    if blamed := means in ('short', 'spare') and _BLAME.search(masked):
        truth = [side] if (side := _left(means, data).get(blamed.lastgroup)) else truth
    facts = [text for _, text in truth]
    return WRONG, facts + [item.text for item in known if item.text and item.text not in facts][:1]


def _difference(claim, value, masked, data, planned):
    """"19 days faster": the difference between the two suppliers, and which of them is faster. None when it is not one of them."""
    waits, lead, left = data.truth.get('wait', {}), data.truth.get('lead', {}).get('current'), data.truth.get('left', {})
    late, normal = re.search(r'\b(?:delayed|late)\b', masked), _NORMALLY.search(masked)
    gains = [item[0] - waits['backup'][0] for item in ((None if normal else waits.get('current')), (None if late else lead)) if item and 'backup' in waits]
    if claim.means == 'change' and len(left) == 2:
        gains.append(left['backup'][0] - left['current'][0])
    if planned or value not in [abs(gain) for gain in gains]:
        plain = gains and not planned and re.search(rf'\b(?:back-?\s?up|current)\s+supplier\s+(?:is|delivers|arrives|takes)\s+{_LINK}#\s+(?:faster|sooner|quicker|slower|longer|later)\b', masked) and not _MAYBE.search(masked)
        return (WRONG, [waits[who][1] for who in ('current', 'backup') if who in waits]) if plain and 'current' in waits else None
    if claim.means == 'change':
        return '', []
    first = re.search(r'\b(?:(?P<backup>back-?\s?up)|(?P<current>current))\s+supplier\b[^#]*#', masked)
    ahead = next(gain for gain in gains if abs(gain) == value) * (-1 if first and first['current'] and not first['backup'] else 1) * (-1 if claim.means == 'slower' else 1)
    return ('', []) if ahead >= 0 or not first else (WRONG, [waits[who][1] for who in ('current', 'backup') if who in waits])


# ---- figures that change from row to row: the price, and any other figure under the user's own name

_UP = r'(?:r[oi]se[ns]?|rising|up|increas\w+|gain\w*|climb\w*|jump\w*|gr[oe]w\w*|surg\w+|higher|upward\w*|uptick|appreciat\w+|recover\w*|rebound\w*)'
_DOWN = r'(?:f[ae]ll\w*|down|decreas\w+|declin\w+|drop\w*|los[ts]\w*|slip\w*|slid\w*|lower|plung\w+|downward\w*|downtick|dip\w*|depreciat\w+|reduc\w+)'
_MOVE = rf'(?:(?P<up>\b{_UP}\b(?!\s+to\s+#\s+(?:of|more)))|(?P<down>\b{_DOWN}\b)|(?P<any>\b(?:chang\w+|mov\w+)\b))'
_MOVES = re.compile(_MOVE)
_BY = re.compile(rf'{_MOVE}\s+(?:(?:in|of)\s+(?:the\s+)?(?:share\s+|stock\s+)?(?:price|volume)s?\s+)?(?:(?:by|of|is|was|a|an|the|about|around|nearly|almost|approximately|roughly|only|just|over|under|more|less|(?<=more\s)than|(?<=less\s)than|at|least|slightly|sharply)\s+){{0,4}}#')
_THEN_MOVE = re.compile(rf'#\s+(?:(?!before|after|then|and|but|while|below|above|to|on|in|is|are|was|were|has|had|have|remains?|stays?|shows?|suggests?|means?|with|of)\w+\s+)?{_MOVE}')
_SAID = re.compile(r'\b(?:rose|risen|fell|fallen|gained|dropped|declined|climbed|jumped|increased|decreased|lost|grew|grown|surged|plunged|slipped|recovered|is|was|has|have|had|shows?|showed|fluctuated|ranged|moved|volatile|reached|closed)\b')
_IN_ALL = r'(?:(?:in|over|during|for|of)\s+(?:the|this)\s+(?:\w+\s+)?(?:period|days|rows|data)\s+)?'
_LEVELS = [(means, re.compile(words)) for means, words in (
    ('high', rf'\b(?:highest|high|highs|peak\w*|maximum)\s+(?:(?!to\b|before\b|and\b|then\b)\w+\s+){{0,2}}?{_IN_ALL}{_LINK}#'), ('high', r'#\s+(?:high|peak|maximum)\b'), ('low', rf'\b(?:lowest|low|lows|minimum|bottom)\s+(?:(?!to\b|before\b|and\b|then\b)\w+\s+){{0,2}}?{_IN_ALL}{_LINK}#'), ('low', r'#\s+(?:low|minimum)\b'),
    ('previous?', rf'\bprevious\s+(?:price|volume)\s+{_LINK}#'), ('now', rf'\b(?:current|latest|last|today[\'’]?s?|newest|present|recent|closing)\s+(?:\w+\s+)?(?:price|volume)\s+{_LINK}#'), ('now', rf'\b(?:now|currently)\s+{_LINK}#'), ('now', rf'\b(?:price|volume)\s+(?:is|stands|sits)\s+(?:now\s+|currently\s+)?(?:at\s+)?#'),
    ('now?', rf'\b(?:clos\w+|end(?:s|ed)|stands?|stood|trad\w+|price|volume)\s+{_LINK}#'), ('first?', rf'\b(?:start\w*|open\w*|first|initial\w*)\s+(?:\w+\s+)?{_LINK}#'))]
_ADVICE = re.compile(r'\b(?:stop\W?loss\w*|stop\s+order|target\w*|threshold|trigger\w*|alert\w*|limit\s+order|take\W?profit|entry|exit|could|may|might|would|should|must|can|will|next|further)\b')
_ELSE = re.compile(r'\b(?:interest|inflation|markets?|exposure|revenues?|costs?|liquidity|rates?|portfolio|position)\b')
_OFF = re.compile(r'#\s+(?:below|above|under|over|off|away|from|short\s+of|less|more)\b')
_WHOLE = re.compile(r'\bfirst\b[^#~]*\b(?:last|latest|newest|final)\b|\bsince\s+the\s+(?:first|start)|\b(?:over|during|across|in)\s+(?:the\s+)?(?:(?:whole|entire|full)\s+)?period\b')
_LAST = re.compile(r'\b(?:last|latest|final)\s+(?:day|row|date|step|session)\b')


def _span(masked):
    return 'whole' if _WHOLE.search(masked) else 'last' if _LAST.search(masked) else ''


def _sign(number):
    return (number > 0) - (number < 0)


def _series(number, masked, numbers, before, series, data):
    """(kind or '', facts, claim) for a number about a figure with dated rows. ``series`` is its (name, values, unit, facts)."""
    name, rows, unit, facts = series
    clause, value, known = _clause(masked), number.value, data.has(number)
    otherwise = (UNSURE if known else UNKNOWN), [], None
    target, negative, condition, wished = _planned(masked, clause, number)
    planned = target or negative or condition or wished or bool(_ADVICE.search(clause))
    went = [f'{name}: first {phrase(show(rows[0]), unit)}, newest {phrase(show(rows[-1]), unit)}.'] if len(rows) > 1 else []
    here = masked.index('#')
    if pair := next((match for match in _FROM_TO.finditer(masked) if '#' in match[0]), None):
        spot = [item for item in numbers if item.kind != 'date']
        place, first = next(at for at, item in enumerate(spot) if item is number), '#' in (pair['a'], pair['c'])
        other = spot[place + 1 if first else place - 1] if 0 <= (place + 1 if first else place - 1) < len(spot) else None
        if other is not None and other.value is not None and other.kind != 'percent' and number.kind != 'percent':
            a, b = (value, other.value) if first else (other.value, value)
            if pair['c']:
                return ('', [], None) if {a, b} == {min(rows), max(rows)} and not planned else otherwise
            word = [match.lastgroup for match in _MOVES.finditer(masked[:pair.start()])]
            way = {'up': 1, 'down': -1}.get(word[-1] if word else None, 0)
            steps = [rows[y] - rows[x] for x in range(len(rows)) for y in range(x + 1, len(rows)) if (rows[x], rows[y]) == (a, b) and (not (span := _span(masked)) or (x, y) == (0 if span == 'whole' else len(rows) - 2, len(rows) - 1))]
            if steps and not planned:
                return ('', [], None) if not way or way in map(_sign, steps) else (WRONG, went, None)
            if not planned and way and not _span(masked) and a in rows and b in rows and way == _sign(b - a) and went:
                return WRONG, went, None                       # both are prices of the user, but it went the other way
            return otherwise
    if number.kind == 'percent' and re.search(r'#[^#~]*\bfrom\b[^#~]*~[^#~]*\bto\b[^#~]*~', masked):
        first, second = numbers[[item is number for item in numbers].index(True) + 1:][:2]
        a, b = first.value, second.value
        if not {first.kind, second.kind} & {'date', 'percent'} and (not a or b is None or not _equal(abs(value), abs((b - a) / a * 100), number.places, 'percent')):
            return otherwise                                   # "9.3% from its peak of 97 to 78": not the change between those two
    if number.kind == 'percent' or _BY.search(clause) or re.search(r'~\s*\(\s*#', masked) or not _OFF.search(clause) and (_THEN_MOVE.search(clause) and number.kind != 'percent'):
        return _moved(number, masked, clause, before, rows, facts or went, planned, otherwise)
    to = re.search(rf'\b(?:to|reach\w*|hit\w*)\s+{_LINK}#', clause)
    words = [match.lastgroup for match in _MOVES.finditer(masked[:here])]
    if to and words:                                           # "fell to 97"
        way, at = {'up': 1, 'down': -1}.get(words[-1], 0), [index for index, row in enumerate(rows) if row == value and index]
        if planned:
            return otherwise
        if at and re.search(r'\b(?:last|latest|final)\s+(?:day|row|date|step)\b', masked) and len(rows) - 1 not in at:
            return otherwise
        if at:
            return ('', [], None) if not way or any(way in (_sign(rows[index] - rows[index - 1]), _sign(rows[index] - rows[0])) for index in at) else (WRONG, went, None)
        later = _MOVES.search(masked[here:])
        return (WRONG, went, None) if value not in rows and _SAID.search(masked) and not later and went and not _ROUGH.search(clause) else otherwise
    level = None if _OFF.search(clause) or re.search(r'\b(?:spread|difference|between|range)\b', clause) else next((means for means, found in _LEVELS if found.search(clause)), None)
    if planned or not level or level == 'first?' and re.search(r'\b(?:high|low)\w*\b', clause):
        return otherwise
    true, text = {'high': (max(rows), f'Highest {name.lower()}: {phrase(show(max(rows)), unit)}.'), 'low': (min(rows), f'Lowest {name.lower()}: {phrase(show(min(rows)), unit)}.'),
                  'first?': (rows[0], ''), 'previous?': (rows[max(len(rows) - 2, 0)], '')}.get(level, (rows[-1], f'Newest {name.lower()}: {phrase(show(rows[-1]), unit)}.'))
    if value == true:
        return '', [], None
    return (WRONG, [text], None) if not level.endswith('?') and not _BOUND.search(masked) and not _ROUGH.search(masked) and not (level == 'now' and re.search(r'\bwas\b', clause) and known) else otherwise


def _moved(number, masked, clause, before, rows, facts, planned, otherwise):
    """"Fell by 3 USD (3%)": a change between rows, with its direction."""
    value, percent = number.value, number.kind == 'percent'
    if before and before.means == 'moved' and re.search(r'~\s*\(\s*#', masked):
        way = before.who
    else:
        match = _BY.search(clause) or _THEN_MOVE.search(clause)
        way = match and match.lastgroup
    if not way or planned or len(rows) < 2:
        return otherwise
    sign = {'up': 1, 'down': -1}.get(way, 0)

    def change(early, later):
        return None if percent and early <= 0 else (later - early) / early * 100 if percent else later - early

    def fits(true):
        return true is not None and (not sign or _sign(true) in (sign, 0)) and _equal(abs(value), abs(true), number.places, 'percent' if percent else '')
    whole, last = change(rows[0], rows[-1]), change(rows[-2], rows[-1])
    recent, overall = re.search(r'\b(?:last|latest|recent\w*|yesterday|previous)\b', clause), re.search(r'\b(?:period|overall|total|since|first|entire|whole)\b', clause)
    if _WHOLE.search(masked):
        recent, overall = None, True
    bound = _BOUND.search(clause)
    if fits(whole) and not (recent and not overall and len(rows) > 2 and not fits(last)) or fits(last) and not (overall and not recent):
        return ('', [], _Claim('moved', way, True)) if not bound else otherwise
    if any(fits(change(early, later)) for at, early in enumerate(rows) for later in rows[at + 1:]):
        return UNSURE, [], None                                # it fits two other rows
    trues = [true for true in (whole, last) if true is not None and _sign(true) == sign]
    if bound and any(abs(true) > value if bound['more'] else abs(true) < value for true in trues):
        return otherwise
    if _ROUGH.search(clause) and any(abs(abs(true) - value) <= abs(true) * Decimal('.15') for true in trues):
        return UNSURE, [], None
    asserted = _SAID.search(clause) and not _OFF.search(clause) and facts
    return (WRONG, facts, None) if asserted else otherwise


def _about(number, masked, data):
    """The rows a number in a sentence is about: a figure the clause names, else the price. None when it is about something else."""
    clause = _clause(masked)
    named = [(clause.rfind(name, 0, clause.index('#')), name, item) for name, *item in data.labels if re.search(rf'\b{re.escape(name)}\b', clause)]
    if named:
        at, name, (kind, values, unit, _) = max(named)
        if (at >= clause.rfind('price', 0, clause.index('#'))) and (number.kind in ('', kind, 'percent')):
            return name.capitalize(), values, unit, []
    counted = [item for item in data.labels if number.kind == item[1] == 'count']
    if len(counted) == 1 and data.pack == 'finance':
        return counted[0][0].capitalize(), counted[0][2], counted[0][3], []
    if not data.prices or number.kind not in ('money', 'percent', '') or named or _ELSE.search(clause[:clause.index('#')]) and not re.search(r'\bprices?\b', clause):
        return None
    if number.kind == '' and re.search(rf'#\s+(?!{_MOVE}|\W)', clause) and not re.search(r'\bprices?\b', clause):
        return None
    return 'Price', data.prices, data.price_unit, [data.facts[key]['text'] for key in ('change', 'last_change') if key in data.facts]


def _named(number, masked, data):
    """A figure under the user's own name in data with one row, such as "Warehouse capacity": (kind or '', facts), or None."""
    clause = _clause(masked)
    for name, kind, values, unit, said in data.labels:
        words = re.escape(name).replace(r'\ ', r'\s+')
        if number.kind and number.kind != kind:
            continue
        near = re.search(rf'\b{words}\b\s+(?P<is>is|are|was|were|of|at|to|stands\s+at|=)?\s*{_LINK}#|#\s+(?:of\s+|in\s+)?{words}\b', clause)
        if not near:
            continue
        target, negative, condition, wished = _planned(masked, clause, number)
        if number.value == values[-1] and not negative:
            return '', []
        if near['is'] in ('is', 'are', 'of', 'stands at') and number.value not in values and not (target or negative or condition or wished or _MAYBE.search(clause) or _BOUND.search(masked) or _ROUGH.search(masked)):
            return WRONG, [said[-1]]
    return None


# ---- the check

def _judge(sentence, data):
    """The notes for one sentence."""
    numbers, notes, results, before = _numbers(sentence, data.nouns), [], [], None
    for at, number in enumerate(numbers):
        known, claim = (UNSURE if data.has(number) else UNKNOWN), None
        if data.pack == 'finance' and number.kind == 'other' and re.fullmatch(r'[\d.,]+', sentence[number.start:number.end]) and data.has(number._replace(kind='')):
            number = numbers[at] = number._replace(kind='')
        if number.kind == 'date' or number.value is None:
            results.append([number, known if number.kind == 'date' else UNSURE, []])
            continue
        masked = _mask(sentence, numbers, at)
        if data.pack == 'finance':
            kind, facts, claim = _dated(number, masked, numbers, before, data, known)
        elif (named := _named(number, masked, data)) is not None:
            kind, facts = named
        elif number.kind == 'rate':
            kind, facts = _rate(number, masked, data, known)
        else:
            claims = _claims(masked, _clause(masked), number, data, before)
            kind, facts = _from_to(number, masked, numbers, at, data) or _verdict(number, masked, claims, data)
            claim = claims[0] if claims else None
        if not (number.quiet and kind != WRONG):
            results.append([number, kind, facts])
        before = claim
    days = [item for item in results if item[0].kind == 'date']
    if len(days) == 2 and data.dates[0] and all(_same_day(item[0].value, day) for item, day in zip(days, (data.dates[0], data.dates[-1]))):
        days[0][1] = days[1][1] = ''                           # from the first row to the last
    if len(days) == 1 and days[0][1] == UNSURE and any(kind in ('', WRONG) and item.kind == 'money' for item, kind, _ in results):
        days[0][1] = ''                                        # the price on that day was compared
    for number, kind, facts in results:
        note = {'kind': kind, 'say': SAY.get(kind), 'number': ' '.join(sentence[number.start:number.end].split()), 'facts': facts}
        if kind and note not in notes:
            notes.append(note)
    return notes


def _dated(number, masked, numbers, before, data, known):
    """(kind or '', facts, claim) for a number in the finance pack."""
    clause = _clause(masked)
    if number.kind == 'day' and number.value in data.spans and re.search(r'\b(?:over|during|in|across|within|for)\s+(?:the\s+)?(?:(?:past|last|latest|first|these)\s+)?#', masked) and _SAID.search(masked) and not _IF.search(masked) and not _ADVICE.search(clause):
        return '', [], None                                    # "over the last four days": the rows
    if number.kind == 'day' and number.value == 1 and re.search(r'\b(?:in|within)\s+(?:just\s+|only\s+)?#', masked):
        return UNSURE, [], None                                # "in one day"
    series = _about(number, masked, data)
    if series is None:
        return known, [], None
    days = [item for item in numbers if item.kind == 'date']
    if len(days) == 1 and number.kind in ('money', 'count') and sum(item.kind == number.kind for item in numbers) == 1 and not _MOVES.search(masked) and not _ADVICE.search(masked) and not any(words.search(clause) for means, words in _LEVELS if means in ('high', 'low')):
        at = [index for index, day in enumerate(data.dates) if _same_day(days[0].value, day)]
        if len(at) == 1 and not _planned(masked, clause, number)[0]:
            line = f'{series[0]} on {data.dates[at[0]]:%-d %B %Y}: {phrase(show(series[1][at[0]]), series[2])}.'
            return ('', [], None) if series[1][at[0]] == number.value else (WRONG, [line], None)
    return _series(number, masked, numbers, before, series, data)


def _rate(number, masked, data, known):
    masked = _NOT_A_NOT.sub(' ', masked)
    clause, sales = _clause(masked), data.truth.get('sales', {}).get('')
    if not sales or re.search(r'\b(?:capacity|suppliers?|produc\w+|deliver\w*|order\w*|ship\w*)\b', clause):
        return known, []
    target, negative, condition, wished = _planned(masked, clause, number)
    if target or negative or condition or _BOUND.search(masked) or _ROUGH.search(masked):
        return known, []
    if number.value == sales[0]:
        return '', []
    said = re.search(r'\b(?:sales|sell\w*|sold|demand|daily)\b', masked) and not (wished or _MAYBE.search(clause) or re.search(r'\bto\s+#', masked))
    return (WRONG, [sales[1]]) if said else (known, [])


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
            found = list(dict.fromkeys(match[0].strip() for match in _NUMBER.finditer(sentence) if match[0].casefold() != 'one'))
            return [{'kind': UNSURE, 'say': SAY[UNSURE], 'number': ', '.join(found), 'facts': []}] if found else []
    plan = doc['plan']
    read = {'summary': [{'text': part, 'notes': notes(part)} for part in _sentences(plan['summary'])],
            **{key: [[{'text': part, 'notes': notes(part)} for part in _sentences(text)] for text in plan[key]] for key in ('actions', 'risks')}}
    kinds = [note['kind'] for text in (read['summary'], *read['actions'], *read['risks']) for piece in text for note in piece['notes']]
    return {'line': f'Check the numbers in this plan: {_count(kinds)}. {NO_PROOF}' if kinds else '', **read}
