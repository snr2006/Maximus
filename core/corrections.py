"""What the user types while "Is this right?" is open: a correction, "undo", or a question.

Plain code reads it; no model and no tool is involved, and the text is only ever data. A change is returned as the same
``edits`` a button carries, so the page applies it and ``core.seed_input`` checks everything again from the start. A change
is made at once only when every word and number of the sentence is accounted for (``_settled``). Whatever is not plain (which figure, which row, which unit, "about 12", "2 more") comes back as a question with buttons, never as a
change. Nothing here can start a run.
"""
from copy import deepcopy
from datetime import datetime
from decimal import Decimal, InvalidOperation
import re

from core import plain_words, seed_input, translator
from core.calculator import show
from core.plain_words import DAY_FIGURES, label, phrase
from core.seed_files import ASKS, DECISION, SECOND, SUGGESTED
from utils.seed_readers import SeedError

MAX_TEXT = 1000
MAX_BUTTONS = 8
NOTHING = 'Nothing was changed.'
HELP = ('Type what is wrong, for example “the delay is 12 days, not 10”, or “undo”. Other facts for the personas go in the note under Details. ' + NOTHING)
START = 'Nothing has started. Press “Yes, run it” when the list is right.'

FILLER = re.compile(r'(?:(?:sorry|oops|actually|hmm+|well|also|and|but|then|so|ok(?:ay)?|please|hi|hey|right)\b[\s,.!:;-]*|(?:first|second)(?:ly)?\s*,\s*|(?:no|nope|yes|(?:wait|hold\s+on|hang\s+on)(?:\s+(?:a|one)\s+(?:minute|moment|second|sec))?)\s*(?:[,.!:;-]+\s*|$))+', re.I)
SENTENCES = re.compile(r'(?<!\bmax\.)(?<!\bmin\.)(?<!\bapprox\.)(?<!\best\.)(?<!\bca\.)(?<=[.!?])\s+|\s*\n\s*', re.I)
UNDO = re.compile(r'(?:undo|revert|take\s+(?:that|it)\s+back|go\s+back)(?:\s+(?:that|this|it|(?:the|my)\s+last\s+(?:change|one|correction)))?(?:\s*,?\s*please)?[\s.!]*', re.I)
AGREED = re.compile(r"(?:yes|yep|yeah|ok(?:ay)?|go|go\s+ahead|do\s+it|(?:yes\W*)?(?:run|start)(?:\s+(?:it|now|this|the\s+(?:run|personas|vote|simulation)))*|(?:it|that|this|all|everything)?(?:'s|\s+is)?\s*"
                    r"(?:looks?\s+)?(?:good|right|correct|fine))(?:\s+now)?[\s.!]*", re.I)
POLITE = re.compile(r'(?:can|could|would|will)\s+(?:you|we|i)\s+(?:please\s+)?(?=(?:change|make|set|update|correct|fix|use|put|leave|remove|drop|ignore|exclude|undo|add)\b)', re.I)
WRONG = r"(?:wrong|incorrect|off|a\s+mistake|a\s+typo|not\s+(?:right|correct)|different|something\s+else|too\s+\w+)"
ISNT_RIGHT = re.compile(r"\b(?:is|was|are)(?:n't|\s+not)\s+(?:right|correct)\b", re.I)

ASIDE = re.compile(r"\b(?:why|how\s+come|explain|tell\s+me|remind\s+me|show\s+me|wonder\w*|question|not\s+sure|curious|is(?:n't)?\s+(?:that|this|it)\s+(?:right|correct|true|ok(?:ay)?))\b", re.I)
KEEP = re.compile(r"(?:leave|keep)\b(?!.*\bout\b).*\b(?:as\s+(?:it|they|is|are)|alone|unchanged|the\s+same|like\s+(?:it|that))\b", re.I)
HANDS_OFF = re.compile(r"(?:don't|do\s+not|never|no\s+need\s+to)\s+(?:change|touch|alter|edit|update|modify|correct|remove|drop|delete|leave\s+out)\b", re.I)
NEXT_ORDER = re.compile(r"\s*(?:[,;]|\band\b|\bthen\b)\s*(?:(?:and|then)\s+)*(?=(?:set|make|change|correct|update|leave\s+out|remove|drop|ignore|exclude|delete|undo|add|bring|put)\b)", re.I)

# ---- the words a sentence may hold besides rows, numbers and units: these small words, and the words of the figure that
# changes (FIGURE_WORDS). With any other word the change is only offered.
SAFE = set('a an the my our their its it this that these those there is are was be been should needs need to of on in for at and but while with by as so also just only please now actually really '
           'exactly change changed set make update correct corrected correction fix put replace use instead from into we you i us have has they can figure number value amount day days right real true '
           'mean meant say read not s re m ll ve d'.split())
_SUPPLIER = 'supplier suppliers vendor vendors delivery deliveries current currently'
FIGURE_WORDS = {'stock_on_hand': 'stock stocks inventory hand last lasts', 'daily_sales': 'sales sell sells selling demand daily each every per',
                'normal_lead_time': f'{_SUPPLIER} normal normally usual usually regular standard main lead time times take takes deliver delivers arrive arrives',
                'current_delay': f'{_SUPPLIER} late delay delayed behind overdue', 'backup_lead_time': 'backup delivery deliveries lead time times take takes deliver delivers arrive arrives',
                'backup_extra_cost': 'backup cost costs extra more higher expensive dearer costlier pricier premium surcharge price percent', 'days_of_supply': 'supply supplies reserve reserves provisions last lasts',
                'disruption_days': 'disruption disruptions outage interruption closure blockade last lasts take takes', 'price': 'price prices closed close closing'}
SAFE_OUT = SAFE | set(' '.join(FIGURE_WORDS.values()).split()) | set('row rows leave out remove drop ignore exclude delete skip forget don t do not send count add back bring include tick again too list figures values'.split())
ODD_SIGNS = re.compile(r'[~<>≈≤≥±*^?|{}\[\]\\]')

# ---- the statement
_VOTE = (r"(?:(?:please\s+)?(?:change|set|update|correct|make)\s+)?(?:(?:the|my)\s+)?(?:statement(?:\s+(?:to\s+vote\s+on|being\s+voted\s+on|they\s+vote\s+on))?|what\s+(?:they|the\s+personas)\s+vote\s+on)"
         r"|(?:(?:let|have|make)\s+(?:them|the\s+personas)\s+|(?:they|the\s+personas)\s+(?:should\s+|must\s+)?)?vote\s+on(?:\s+(?:this|the\s+statement))?(?=\s*[:“\"]|\s)")
STATEMENT = re.compile(rf"(?:{_VOTE})\s*(?P<how>should\s+(?:be|say)|must\s+be|to(?:\s+be)?\b|is\b)?\s*(?P<colon>[:=])?\s*(?P<said>.*)", re.I | re.S)
BEFORE_STATEMENT = re.compile(rf"\s*(?:[,;]|\band\b)\s*(?:and\s+)?(?={_VOTE})", re.I)
# "Change", "keep" or "stop" can be about the list as well as a decision to vote on, so those are asked about.
ABOUT_THE_LIST = re.compile(r'(?:change|increase|reduce|raise|lower|cut|hold|keep|move|stop|start|cancel|replace|we|you|i)\b', re.I)

# ---- figures
_N = r'[$€£¥₹]?\s?[+-]?\d(?:[\d.,]*\d)?'
_UNIT = (r"(?:%|per\s?cent\b|(?:units?|pieces|items|boxes|cases)\s*(?:(?:/|per\b|an?\b|each\b|every\b)\s*day\b|daily\b)|days?\b|weeks?\b|months?\b|years?\b|hours?\b|minutes?\b|units?\b|(?:US\s+)?dollars?\b|USD\b|rupees?\b|INR\b"
         r"|euros?\b|EUR\b|pounds?\b|GBP\b|kg\b|tonnes?\b|tons?\b|(?:/|per\b|a\b|each\b|every\b)\s*day\b|daily\b)")
_BARE_DAY = re.compile(r'(?:/|per|a|each|every)\s*day|daily', re.I)
UNIT_AFTER = re.compile(rf'\s*-?\s*({_UNIT})', re.I)
OLD = (re.compile(rf"(?:\band\s+|\bbut\s+)?(?:\bnot|n't|\binstead\s+of|\brather\s+than|\bno\s+longer|\bused\s+to\s+be)\s+(?:be\s+|at\s+)?(?P<old>{_N})(?:\s*{_UNIT})?", re.I),
       re.compile(rf"\b(?:from|change|replace|correct|update)\s+(?:the\s+)?(?P<old>{_N})(?:\s*{_UNIT})?\s*(?:to|with|by|into|->|=>|→)\s*(?={_N})", re.I),
       re.compile(rf"(?P<old>{_N})(?=(?:\s*{_UNIT})?(?:(?!\b(?:and|but|while)\b)[^\W\d]|\s){{0,20}}?\s*(?:\bshould\s+(?:be|read|say)\b|\bmust\s+be\b|\bneeds\s+to\s+be\b|->|=>|→|\bis\s+(?:wrong|incorrect|really|actually)\b))", re.I))
WAS = re.compile(rf'\bwas\s+(?P<old>{_N})(?:\s*{_UNIT})?', re.I)
ARROW = re.compile(r'->|=>|→')
BREAK = re.compile(r'\s*(?:[,;](?!\d)|\band\b|\bbut\b|\bwhile\b)\s*', re.I)
MONTH = r'(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)'
DATE = re.compile(rf'\b(?:\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{MONTH}|{MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?)\b(?:,?\s+\d{{4}}\b)?|\b\d{{4}}-\d\d-\d\d\b', re.I)
ROW = re.compile(r'\brow\s+(\d{1,3})\b', re.I)
LAST = re.compile(r'\b(?:last|latest|newest|most\s+recent|final|current)\b(?!\s+(?:year|month|week|quarter|supplier))', re.I)
NORMAL = re.compile(r'\b(?:normal|normally|usual|usually|regular|standard)\b', re.I)
OURS = re.compile(r'\b(?:normal|normally|usual|usually|current|regular|standard|main|existing|our)\b', re.I)
FIRST = re.compile(r'\b(?:first|oldest|earliest|starting)\b', re.I)
LEAVE = re.compile(r"(?:leave\b(?=.*\bout\b)|remove|drop|ignore|exclude|delete|skip|forget|take)\b|(?:don't|do\s+not)\s+(?:use|include|send|count)\b", re.I)
BRING = re.compile(r'(?:add|include|use|bring|put|tick)\b', re.I)
IN_UNIT = re.compile(rf'\b(?:in|measured\s+in)\s+({_UNIT})', re.I)
UP = r'more|longer|higher|extra|additional|another|add(?:ed)?|increase[ds]?|raised?|extend(?:ed)?|plus|up|rose|risen|grew|grown|jumped|gained|slipped|on\s+top\s+of|too\s+(?:short|low|few|little)'
DOWN = r'less|fewer|shorter|lower|subtract|decreased?|reduced?|cut|shorten(?:ed)?|minus|down|fell|fallen|drop(?:ped)?|remove|lost|used|below|short|off\s+(?:the|of|from)|too\s+(?:long|high|many|much)'
PER_OTHER = re.compile(r'(?:/|\b(?:per|an?|each|every)\b)\s*(?P<unit>week|fortnight|month|quarter|year|hour)\b|\b(?P<word>weekly|monthly|quarterly|yearly|annual(?:ly)?|hourly)\b', re.I)
OTHER_SUPPLIER = re.compile(r'\b(?:second|other|new|another|different|alternative|emergency|spare)\s+(?:supplier|vendor|provider)\b|\b(?:supplier|vendor)\s+[b-z2-9]\b|\bair\s*freight\b', re.I)
RELATIVE = re.compile(rf'\b(?P<word>{UP}|{DOWN})\b|\bby\s+(?=[$€£¥₹]?\d)', re.I)
EARLY = re.compile(r'\b(?:early|earlier|ahead|sooner)\b', re.I)
CHEAPER = re.compile(r'\b(?:less|cheaper|lower|below|under|discount)\b', re.I)
WORDS_FOR_NUMBERS = re.compile(r'\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy'
                               r'|eighty|ninety|hundred|thousand|dozen|half|double|twice)\b', re.I)
MONEY = {'$': 'usd', 'dollar': 'usd', 'us dollar': 'usd', '€': 'eur', 'euro': 'eur', '₹': 'inr', 'rupee': 'inr', 'rs': 'inr', '£': 'gbp', 'pound': 'gbp'}
CARRIED = re.compile(rf"(?:[\s.,:!-]|\b(?:as|for|about|regarding|the|our|my|your|is|was|are|seems?|looks?|figure|number|value|{WRONG}|has|changed|i|mean|meant|of|on|in|list|time|supplier|should|be|it)\b)*", re.I)

_COST = re.compile(r'\b(?:costs?|prices?|priced|expensive|dearer|costlier|pricier|surcharge|premium|charges?)\b|%|\bper\s?cent\b', re.I)
_LEAD = re.compile(r'\b(?:deliver\w*|lead[\s-]*times?|takes?|arriv\w*|ships?|shipping|transit|gets?\s+here|days?|weeks?|times?)\b', re.I)
_CURRENT_LEAD = re.compile(r'\b(?:deliver\w*|lead[\s-]*times?|takes?|arriv\w*|ships?|shipping|transit|(?:normal|usual|current|regular|standard|main)\s+(?:supplier|vendor|time))\b', re.I)
_WORDS = {'stock_on_hand': re.compile(r'\b(?:stock|stocks|inventory)\b', re.I),
          'daily_sales': re.compile(r'\b(?:sales|sell|selling|sold|demand|daily)\b|(?:\b(?:units?|pieces|items)\s*(?:/|per\b|an?\b|each\b|every\b)|\bper\b|\d\s+(?:a|each|every)\b)\s*day\b'
                                   r'|\b(?:units?|pieces|items)\s+(?:(?:a|per|each|every)\s+(?:week|month|quarter|year)|weekly|monthly|yearly)\b|^\W*(?:(?:it\s+is|it.s|make\s+it)\s+)?[\d.,]+\s*(?:(?:/|(?:a|per|each|every)\b)\s*(?:week|month|quarter|year)|weekly|monthly|yearly)\b', re.I),
          'days_of_supply': re.compile(r'\b(?:supply|supplies|reserves?|provisions)\b', re.I),
          'disruption_days': re.compile(r'\b(?:disruptions?|outage|interruption|closure|blockade)\b', re.I),
          'price': re.compile(r'\b(?:prices?|closed?|closing)\b', re.I)}


def read(payload):
    """One typed message -> ``change`` (edits to apply), ``ask`` (a question with buttons), ``answer`` or ``undo``."""
    text = payload.get('text')
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or any(ord(char) < 32 and char not in '\n\t\r' for char in text):
        raise SeedError(f'Type a correction of at most {MAX_TEXT} characters.')
    result = seed_input.prepare(payload.get('fields'))
    if re.search(r'\d{40}', text):
        return _answer(f'That number is too long. {NOTHING}')
    if not any(row['use'] for row in result['fields']['rows']):
        return _answer(f'No row is used now. Tick one under Details first. {NOTHING}')
    return _Message(result, text.replace('\u2019', "'").replace('\r', '\n')).read()


class _Unclear(Exception):
    """Holds (question, hint, options): this part needs a tap. An option is (label, [step, ...])."""


class _Said(Exception):
    """A plain answer; nothing changes."""


def applied(fields, edits):
    """The fields after these edits, as the page makes them."""
    fields = deepcopy(fields)
    for edit in edits:
        *path, last = [int(part) if part.isdigit() else part for part in edit['field'].split('.')]
        place = fields
        for part in path:
            place = place[part]
        place[last] = deepcopy(edit['value'])
    return fields


def plain_reason(text):
    """An answer without "Nothing was changed.", for a card that says so in another way; the general help says nothing."""
    return '' if text == HELP else text.removesuffix(NOTHING).strip()


def _answer(text):
    return {'kind': 'answer', 'text': text}


def _unit(text):
    folded = ' '.join(text.casefold().split())
    if _BARE_DAY.fullmatch(folded):
        return 'units/day'
    folded = translator._spelling(re.sub(r'\s*(?:/|\bper\b|\ban?\b|\beach\b|\bevery\b)\s*(?=day)', '/', folded))
    folded = 'percent' if folded in ('%', 'per cent') else folded
    plain = folded if folded == 'units/day' else re.sub(r's(?=$|/)', '', folded)
    return MONEY.get(plain, plain)


def _fits(metric, said):
    """Whether a unit the user wrote is the unit this figure already has. No unit written always fits."""
    have = _unit(metric['unit'])
    return not said or said == have or said == 'unit' and have.endswith('/day')


def _spoken(unit):
    """The unit as it is stored for a figure."""
    return {'day': 'days', 'percent': 'percent', 'units/day': 'units/day', 'usd': 'USD', 'eur': 'EUR', 'inr': 'INR', 'gbp': 'GBP', 'kg': 'kg'}.get(unit, unit.replace('/day', 's/day') if unit.endswith('/day') else unit + 's')


def _plain_number(text):
    """"1,500" -> "1500"; None when it can be read in more than one way."""
    text = re.sub(r'[$€£¥₹\s]', '', text)
    if not re.fullmatch(r'[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?', text) or re.fullmatch(r'[+-]?[1-9]\d{0,2}\.\d{3}', text):
        return None
    try:
        return show(Decimal(text.replace(',', '')))
    except InvalidOperation:
        return None


def _blank(text, start, end):
    return text[:start] + ' ' * (end - start) + text[end:]


class _Message:
    def __init__(self, result, text):
        self.result, self.fields, self.text = result, result['fields'], text
        # A message that gives the delay as well means the time without it.
        self.tells_delay = any(translator.LATE.search(piece) and re.search(r'\d', piece) and not re.search(r'\btakes?\b', piece, re.I) for piece in BREAK.split(text)) and len(translator.NUMBER.findall(text)) > 1
        self.earlier = []                                      # the sentences before the one that is read
        self.pack, self.metrics = self.fields['pack'], self.fields['metrics']
        self.rows = [at for at, row in enumerate(self.fields['rows']) if row['use']]
        if len(self.rows) > 1:
            self.rows.sort(key=lambda at: seed_input._moment(self.fields['rows'][at]['timestamp']) or datetime.max)

    # ---- the order in which a message is understood

    def read(self):
        parts = [part for part in (FILLER.sub('', ISNT_RIGHT.sub('is wrong', part), count=1) if FILLER.match(part) else ISNT_RIGHT.sub('is wrong', part)
                                   for raw in SENTENCES.split(self.text) for clause in BEFORE_STATEMENT.split(raw) for part in self._orders(clause)) if part.strip(' .!,')]
        whole = FILLER.sub('', self.text.strip(), count=1) if FILLER.match(self.text.strip()) else self.text.strip()
        whole = POLITE.sub('', whole)
        if UNDO.fullmatch(whole.rstrip('? ')):
            return {'kind': 'undo'}
        if AGREED.fullmatch(self.text.strip()) or AGREED.fullmatch(whole):
            return _answer(START)
        if not parts:
            return _answer(HELP)
        if len(parts) > 1 and any(UNDO.fullmatch(part.rstrip('? ')) for part in parts):
            return _answer(f'Type “undo” on its own, then the correction. {NOTHING}')
        polite = [POLITE.sub('', part).rstrip('? ') if POLITE.match(part) else part for part in parts]
        questions = [part for part, asked in zip(polite, parts) if self._question(part, asked)]
        if questions:
            also = ' I only answered the question. To change something, type the correction on its own.' if len(questions) < len(parts) else f' {NOTHING}'
            return _answer(' '.join(dict.fromkeys(self._explain(part) for part in questions)) + also)
        try:
            return self._changes(self._joined(polite))
        except _Said as said:
            return dict(_answer(str(said)), **({'again': True} if HELP in str(said) or 'one correction at a time' in str(said) else {}))       # the words stay in the bar

    def _question(self, part, asked):
        if part != asked or STATEMENT.fullmatch(part):
            return False
        if ASIDE.search(part) or any(ASKS.match(clause) for clause in re.split(r'\s*[,;:–—]\s*', part)[1:] if not re.match(r"(?:do\s+not|don't|(?:should|would|will)\s+be|is\s+(?:now\s+)?\d)\b", clause, re.I)):
            return True
        if re.match(r'(?:has|have|had|was|were|may|might|shall)\s+(?:the|it|they|we|you|our|my|this|that|there)\b', part, re.I):
            return True
        return part.rstrip(' .!"”').endswith('?') or bool(ASKS.match(part)) and not re.match(r"(?:do\s+not|don't|should\s+be|would\s+be|will\s+be)\b", part, re.I)

    def _orders(self, clause):
        """"Ignore the delay and set stock to 25" is two orders. "The delay is wrong, make it 12" is one."""
        if STATEMENT.fullmatch(clause.strip()) or DECISION.match(clause) and not LEAVE.match(clause) and not re.match(r'change\b', clause, re.I):
            return [clause]
        orders, start = [], 0
        for cut in NEXT_ORDER.finditer(clause):
            before, after = clause[start:cut.start()], clause[cut.end():]
            if UNDO.fullmatch(before.strip()) or UNDO.fullmatch(after.strip()) or (re.search(r'\d', before) or LEAVE.match(before) or BRING.match(before)) and (self._named(after) or self._rows_named(after)[0]):
                orders.append(before)
                start = cut.end()
        return orders + [clause[start:]]

    def _joined(self, parts):
        """"The delay is wrong. It is 12 days." is one correction in two sentences."""
        joined = []
        for part in parts:
            if joined and re.search(r'\d', part) and not re.search(r'\d', joined[-1]) and self._only_names(joined[-1]) and not self._named(part):
                joined[-1] = joined[-1].rstrip('.! ') + ', ' + part
            else:
                joined.append(part)
        return joined

    def _changes(self, parts):
        steps, unclear = [], []
        for part in parts:
            try:
                self._part(part, steps, unclear)
            except _Unclear as ask:
                unclear.append(ask.args)
            self.earlier.append(part)
        values = {}
        for step in steps:
            values.setdefault(step['key'], {})[step['change']['new']] = step
        for same in values.values():
            if len(same) > 1:
                steps = [step for step in steps if step['key'] != next(iter(same.values()))['key']]
                name = next(iter(same.values()))['change']['label']
                unclear.append((f'You gave {len(same)} values for {name[:1].lower() + name[1:]}. Which one is right?', '', [(new, [step]) for new, step in same.items()]))
        if len(unclear) > 1:
            raise _Said('More than one part is not clear. Type one correction at a time, and name each figure, for example “delay 12 days”. ' + NOTHING)
        if unclear:
            question, hint, options = unclear[0]
            if steps:
                hint = ' '.join(filter(None, (hint, f'Your other correction{"" if len(steps) == 1 else "s"} ({", ".join(step["change"]["label"].lower() for step in steps)}) will be made with it.')))
            return {'kind': 'ask', 'question': question, 'hint': hint,
                    'options': [dict(self._applied(steps + own), label=text) for text, own in options[:MAX_BUTTONS]]}
        moved = [step for step in steps if step['change']['old'] != step['change']['new']]
        if not moved:
            raise _Said(' '.join(f'{step["change"]["label"]} is already {step["change"]["new"].rstrip(".")}.' for step in steps) + ' ' + NOTHING if steps else HELP)
        return dict(self._applied(moved), kind='change')

    def _applied(self, steps):
        """The edits of these steps, and what to show as crossed out."""
        edits = [edit for step in steps for edit in step['edits']]
        added = [step for step in steps if step.get('add')]
        if added:                              # a new figure moves the others, so the lists are sent whole
            fields = applied(self.fields, edits)
            known = translator.KNOWN[self.pack]
            for step in added:
                name, unit, value = step['add']
                at = sum(translator._canonical(metric['name']) in known[:known.index(name)] for metric in fields['metrics'])
                fields['metrics'].insert(at, {'name': name, 'unit': unit, 'use': True})
                for row in fields['rows']:
                    row['values'].insert(at, value)
            edits = [{'field': 'metrics', 'value': fields['metrics']}, {'field': 'rows', 'value': fields['rows']}] \
                + [edit for edit in edits if edit['field'] == 'statement']
        changes = [dict(step['change'], key=step['key']) for step in steps]
        told = '; '.join(f'{change["label"]} is now “{change["new"].rstrip(".")}”' if change['key'] == 'statement' else f'{change["label"]}: {change["old"] or "added"} → {change["new"]}' for change in changes)
        return {'edits': edits, 'changes': changes, 'note': f'{told}{"" if told.endswith(".") else "."} Type “undo” to take it back.'}

    # ---- one sentence

    def _part(self, part, steps, unclear):
        said = STATEMENT.fullmatch(part)
        if said:
            steps.append(self._statement(said['said'], said['colon'] or said['how']))
            return
        plain = part.strip(' “”"').rstrip('.!').casefold()
        if known := next((text for text in SUGGESTED if text.rstrip('.').casefold() == plain), None):
            steps.append(self._vote(known))
            return
        if not re.search(r'\d', part) or LEAVE.match(part) and not re.search(r'\d', self._rows_named(part)[1]):
            steps += self._without_number(part)
            return
        own, asked = [], []
        olds = self._figures(part, own, asked)
        if own and not asked:
            self._settled(part, own, olds)
        elif own:
            self._settled(part, own, olds, asked)
        steps += own
        unclear += asked

    def _settled(self, part, steps, olds=(), asked=(), safe=SAFE):
        """Raises _Unclear with one button unless every word, name and old number of the sentence is accounted for by these steps."""
        if not asked and all(step['change']['old'] == step['change']['new'] for step in steps):
            return
        rest = re.sub(r'\b(?:increase|raise|extend|reduce|lower|decrease|cut|shorten)\b(?=\D*\bto\s+[$€£¥₹]?\s?\d)|\bmust\s+be\b|\bon\s+hand\b', ' ', DATE.sub(' ', ROW.sub(' ', part)), flags=re.I)
        for pattern in (*OLD[:2], *((LAST, FIRST) if len(self.rows) > 1 else ()), re.compile(rf'\b(?:is|was|are)\s+{WRONG}(?!\w)', re.I)):
            rest = pattern.sub(lambda match: ' ' * len(match.group()) if pattern not in OLD[:2] else match.group() if pattern is OLD[1] else ' ', rest)
        rest = ARROW.sub(' ', re.sub(r'\b(?:from|replace)\b', ' ', rest, flags=re.I))
        offered = [step for _, _, options in asked for _, own in options for step in own]
        odd = bool(ODD_SIGNS.search(rest))
        for piece in BREAK.split(rest):
            values = {_plain_number(match.group()) for match in translator.NUMBER.finditer(piece)}
            mine = [step for step in [*steps, *offered] if values & {_plain_number(match.group()) for key in ('old', 'new') for match in translator.NUMBER.finditer(step['change'][key])}] or [*steps, *offered]
            words = set(safe)
            for name in (step['key'].split(':', 1)[-1].removeprefix('use ') for step in mine):
                words |= set(FIGURE_WORDS.get(translator._canonical(name), '').split()) | set(re.findall(r'[^\W\d_]+', label(name).casefold()))
                words |= {word + 's' for word in re.findall(r'[^\W\d_]+', label(name).casefold())}
                if name.startswith('backup'):
                    piece = SECOND.sub(' ', piece)
            piece = re.sub(rf'(?<=\d)\s*-?\s*(?:{_UNIT})(?:\s+(?:each|every)\s+day\b)?|\bin\s+(?:{_UNIT})', ' ', piece, flags=re.I)
            odd = odd or any(word not in words for word in re.findall(r'[^\W\d_]+', piece.casefold()))
        done = {step['key'].split(':', 1)[-1].removeprefix('use ') for step in [*steps, *offered]}
        pieces = BREAK.split(part)
        decision = [piece for piece in pieces if not re.search(r'\d', piece) and DECISION.match(piece) and not self._named(piece)]        # "sell now, the last price is 98"
        named = {self.metrics[at]['name'] for piece in pieces for at in self._used(self._named(piece))
                 if not ('backup_lead_time' in done and SECOND.search(part) and not OURS.search(piece) and translator._canonical(self.metrics[at]['name']) == 'normal_lead_time')}       # "it takes 6 days"
        now = {_plain_number(match.group()) for step in [*steps, *offered] for match in translator.NUMBER.finditer(step['change']['old'])}
        strange = [old for old in olds if _plain_number(old) not in now]
        partly = named - done or strange or decision
        if asked and (odd or partly) or len({step['key'] for step in steps}) < len(steps) and (odd or partly):
            raise _Said(f'Not every part is clear. Type one correction at a time, for example “delay 12 days”. {NOTHING}')
        if not asked and (odd or partly):
            told = '; '.join(f'{step["change"]["label"]}: {step["change"]["old"] or "added"} → {step["change"]["new"]}' for step in steps)
            hint = f'{strange[0]} is not the value on the list.' if strange else 'The rest of what you typed was not understood.' if partly else ''
            raise _Unclear('Only this change?' if partly else 'Is this what you mean?', hint, [(told, steps)])

    # ---- the statement being voted on

    def _vote(self, text):
        return {'key': 'statement', 'edits': [{'field': 'statement', 'value': text}],
                'change': {'label': 'The statement', 'old': self.fields['statement'], 'new': text}}

    def _decides(self, text):
        """A decision made of the words of this pack's own statements, such as "Do not switch to the backup supplier now."""
        words = lambda said: set(re.findall(r'[a-z]+', said.casefold()))
        return text in SUGGESTED or bool(DECISION.match(text)) and len(text.split()) > 1 and words(text) <= set('do not don t we should must please to the from with'.split()).union(*map(words, plain_words.STATEMENTS.get(self.pack, ())))

    def _offer(self, question, first=()):
        texts = [*first, *(item for item in self.result['suggested'] if item != self.fields['statement'] and item not in first)]
        raise _Unclear(question, 'They can only support or oppose it, so it must be a statement.', [(text, [self._vote(text)]) for text in texts])

    def _statement(self, text, how):
        ask, how = 'What should the personas vote on?', ' '.join((how or '').casefold().split())
        if not how and re.fullmatch(r"(?:(?:looks?|seems?)\s+)?(?:good|right|fine|ok(?:ay)?|correct)[\s.!]*", text, re.I):
            raise _Said(START)
        quoted = how in (':', '=') or re.fullmatch(r'\s*[“"\'].*[”"\'][\s.]*', text, re.S)
        # "..., not <the whole statement as it is now>" names the old one. Any other "not" belongs to the new statement.
        old = re.search(r'\s*,\s*(?:and\s+)?(?:not|instead\s+of|rather\s+than)\s+(.+)$', text, re.I | re.S)
        if old and re.sub(r'\W+', ' ', old[1]).strip().casefold() == re.sub(r'\W+', ' ', self.fields['statement']).strip().casefold():
            text = text[:old.start()]
        order = NEXT_ORDER.search(text)
        if order and not re.match(r'\s*[“"]', text) and (self._named(text[order.end():]) or self._rows_named(text[order.end():])[0]):
            raise _Said(f'Type the statement and the other changes as separate sentences. {NOTHING}')
        text = ' '.join(text.split()).strip(' “”"\'')
        if text.endswith('?'):
            self._offer(ask, [item for item in plain_words.suggestions(self.pack, text) if item not in plain_words.STATEMENTS.get(self.pack, ())])
        if len(text.split()) < 2 or re.search(rf'\b{WRONG}\b', text, re.I) and not DECISION.match(text):
            self._offer(ask)
        if not quoted and not DECISION.match(text) and re.match(r"(?:should|shall|looks?|seems?|was|has|isn't|not|ok(?:ay)?|good|(?:the\s+)?(?:opposite|reverse|other|first|second|same|something|anything|one|next))\b", text, re.I):
            self._offer(ask)
        text = text[0].upper() + text[1:] + ('' if text[-1] in '.!' else '.')
        if len(text) > seed_input.MAX_STATEMENT:
            raise _Said(f'The statement is longer than {seed_input.MAX_STATEMENT} characters. {NOTHING}')
        if re.search(r'(?:,|;|\band\b)[^,;]*\d', text) and self._named(re.split(r',|;|\band\b', text, maxsplit=1)[1]):
            raise _Said(f'Type the statement and the figures as separate sentences. {NOTHING}')
        if not quoted and not self._decides(text):
            self._offer(f'Should the personas vote on “{text}”?', [text])
        return self._vote(text)

    # ---- sentences without a number

    def _without_number(self, part):
        named = self._named(part)
        if KEEP.match(part) and (named or not DECISION.match(part)) or HANDS_OFF.match(part) and (named or re.search(r'\b(?:statement|list|rows?|anything|it|this|that)\b', part, re.I)):
            raise _Said(NOTHING)
        if LEAVE.match(part):
            steps = self._leave(part)
            self._settled(part, steps, safe=SAFE_OUT)
            return steps
        if BRING.match(part) and (back := self._unticked(part)):
            steps = [self._tick(at, True) for at in back]
            self._settled(part, steps, safe=SAFE_OUT)
            return steps
        unit = IN_UNIT.search(part)
        if unit and not re.search(r"\b(?:not|never|no)\b|n't\b", part, re.I) and len(named) == 1 and len(self.rows) == 1 and (at := self._used(named)):
            at, row = at[0], self.rows[0]
            steps = [self._set(row, at, self.fields['rows'][row]['values'][at], _spoken(_unit(unit[1])))]
            self._settled(part, steps)
            return steps
        if self._names(part) == {'current_delay'} and re.search(r"\b(?:no|not|isn't|without|never)\b", part, re.I) and (at := self._used({'current_delay'})) and len(self.rows) == 1:
            raise _Unclear('Is the current supplier not late at all?', '', [('Yes, the delay is 0 days', [self._set(self.rows[0], at[0], '0')])])
        if WORDS_FOR_NUMBERS.search(part):
            raise _Said(f'Write the number in digits, for example 12. {NOTHING}')
        if DECISION.match(part) and len(part.split()) > 2 and not (named and ABOUT_THE_LIST.match(part)):
            text = part.strip(' “”"')
            text = text[0].upper() + text[1:] + ('' if text[-1] in '.!' else '.')
            if len(text) <= seed_input.MAX_STATEMENT:
                if re.search(r'\b(?:start|run|begin)\b', part, re.I) and not named:
                    raise _Said(START)
                if re.search(r'\b(?:minute|moment|corrections?|changes|last\s+change|rows?|list|columns?)\b', part, re.I) and not re.match(r'change\b', part, re.I):
                    raise _Said(HELP)
                if ABOUT_THE_LIST.match(part) or not self._decides(text):
                    self._offer(f'Should the personas vote on “{text}”?', [text])
                return [self._vote(text)]
        if named and (at := self._used(named)):
            shown = ', '.join(f'{label(self.metrics[index]["name"]).lower()} is {self._now(index)}' for index in at)
            raise _Said(f'On the list, {shown}. Type the right number, for example “{label(self.metrics[at[0]]["name"]).lower()} 12”. {NOTHING}')
        raise _Said(HELP)

    def _leave(self, part):
        steps, said = [], LEAVE.match(part)
        if re.search(r"\b(?:not|keep|use|but|except|only|instead)\b|n't\b", part[said.end() if said else 0:], re.I):
            raise _Said(f'Type only what to leave out, for example “leave out the sales”. {NOTHING}')
        for piece in BREAK.split(part):
            rows, text = self._rows_named(piece)
            at = self._used(self._named(text))
            if len(at) > 1:
                raise _Unclear('Which one should be left out?', '', [(f'{label(self.metrics[index]["name"])}: {self._now(index)}', [self._tick(index, False)]) for index in at])
            if at and rows or not at and not rows and piece.strip(' .!'):          # one value of a row cannot be left out alone
                raise _Said(f'Type what to leave out, for example “leave out the sales” or “leave out row 1”. {NOTHING}')
            steps += [self._tick(index, False) for index in at]
            steps += [{'key': f'row {row}', 'edits': [{'field': f'rows.{row}.use', 'value': False}], 'change': {'label': f'Row {self._when(row)}', 'old': 'used', 'new': 'left out'}} for row in dict.fromkeys(row for _, row in rows)]
        if not steps:
            raise _Said(HELP)
        gone = {step['key'] for step in steps}
        if len([key for key in gone if key.startswith('row ')]) >= len(self.rows):
            raise _Said(f'At least one row is needed. {NOTHING}')
        if len([key for key in gone if key.startswith('use ')]) >= sum(metric['use'] for metric in self.metrics):
            raise _Said(f'At least one figure is needed. {NOTHING}')
        return steps

    def _tick(self, index, use):
        name, now = self.metrics[index]['name'], self._now(index)
        return {'key': f'use {name}', 'edits': [{'field': f'metrics.{index}.use', 'value': use}],
                'change': {'label': label(name), 'old': now if use is False else 'left out', 'new': 'left out' if use is False else now}}

    def _unticked(self, part):
        names = self._named(part, used=False)
        return [at for at, metric in enumerate(self.metrics) if not metric['use'] and translator._canonical(metric['name']) in names]

    # ---- which figure

    def _names(self, text):
        """The pack's own figures these words are about."""
        found = {name for name in ('stock_on_hand', 'daily_sales') if _WORDS[name].search(text)} if self.pack == 'supply_chain' else \
            {name for name in translator.KNOWN.get(self.pack, ()) if _WORDS[name].search(text)}
        if self.pack != 'supply_chain':
            return found
        late, backup = translator.LATE.search(text), SECOND.search(text)
        if backup:
            cost, lead = _COST.search(re.sub(r'%|\bper\s?cent\b', ' ', text) if _CURRENT_LEAD.search(text) else text), _LEAD.search(text)      # "takes 20% longer" is no cost
            found |= {'backup_extra_cost'} if cost or not lead and not late else set()
            found |= {'backup_lead_time'} if lead or late or not cost else set()
            found |= {'current_delay'} if late else set()
        elif OTHER_SUPPLIER.search(text):                       # never taken for the supplier on the list
            found |= {'backup_lead_time', 'normal_lead_time'} | ({'backup_extra_cost'} if _COST.search(text) else set())
        elif late or EARLY.search(text):
            found.add('current_delay')
        elif _COST.search(text) and not found:
            found.add('backup_extra_cost')
            found |= {name for metric in self.metrics if metric['use'] and (name := translator._canonical(metric['name'])) not in translator.KNOWN[self.pack] and _COST.search(label(metric['name']))}
        elif _CURRENT_LEAD.search(text) and not found:
            found.add('normal_lead_time')
        return found

    def _named(self, text, used=True):
        """Figures named in the text: the pack's own, and any other figure on the list by all the words of its name."""
        words = {translator._stem(word) for word in re.findall(r'[a-z]+', text.casefold())}
        others = {}
        for metric in self.metrics:
            name = translator._canonical(metric['name'])
            said = [translator._stem(word) for word in re.findall(r'[a-z]+', label(metric['name']).casefold())]
            if metric['use'] == used and name not in translator.KNOWN.get(self.pack, ()) and said and set(said) <= words:
                others[name] = len(said)
        if re.search(r'\bopen(?:ing|ed)?\b', text, re.I):
            others.update({name: 1 for metric in self.metrics if (name := translator._canonical(metric['name'])) == 'open' and metric['use'] == used})
        if others.keys() & {'open', 'high', 'low'} and not re.search(r'\bclos', text, re.I):          # "the opening price" is not the price
            return set(others)
        longer = {name for name, size in others.items() if size > 1}
        if longer:
            return longer
        found = set(others) | self._names(text)
        # "The reserve" with both Supplies and Fuel reserve on the list: a loose word that another figure shares is not enough.
        exact = any(set(map(translator._stem, re.findall(r'[a-z]+', label(name).casefold()))) <= words for name in found)
        if found and not exact and not SECOND.search(text):
            for metric in self.metrics:
                shared = words & {translator._stem(word) for word in re.findall(r'[a-z]+', label(metric['name']).casefold())}
                if metric['use'] == used and translator._canonical(metric['name']) not in translator.KNOWN.get(self.pack, ()) and any(pattern.search(word) for word in shared for pattern in (*_WORDS.values(), _COST, translator.LATE)):
                    found.add(translator._canonical(metric['name']))
        return found

    def _used(self, names):
        return [at for at, metric in enumerate(self.metrics) if metric['use'] and translator._canonical(metric['name']) in names]

    def _only_names(self, piece):
        """"The delay", "about the delay" or "the delay is wrong": words that only say which figure is meant."""
        if not self._named(piece):
            return False
        rest = piece
        for pattern in (*_WORDS.values(), translator.LATE, SECOND, _COST, _CURRENT_LEAD, re.compile(r'\b(?:extra|normal|usual|current|daily|on\s+hand)\b', re.I)):
            rest = pattern.sub(' ', rest)
        for metric in self.metrics:
            rest = re.sub(rf'\b{re.escape(label(metric["name"]))}s?\b', ' ', rest, flags=re.I)
        return CARRIED.fullmatch(rest) is not None

    # ---- which row

    def _when(self, row):
        return plain_words._day(self.fields['rows'][row]['timestamp']) if self.fields['rows'][row]['timestamp'] else str(row + 1)

    def _rows_named(self, text):
        """([(where, row)] for each row the words name; the text without the digits that only name a row)."""
        found = []
        for match in ROW.finditer(text):
            at = int(match[1]) - 1
            if at not in self.rows:
                raise _Said(f'There is no row {match[1]} on the list. {NOTHING}')
            found.append((match.start(), at))
            text = _blank(text, *match.span())
        for match in DATE.finditer(text):
            text = _blank(text, *match.span())
            if len(self.rows) > 1:
                days = [at for at in self.rows if self._same_day(match.group(), self.fields['rows'][at]['timestamp'])]
                if len(days) != 1:
                    raise _Said(f'{"No row is" if not days else "More than one row is"} from {match.group()}. {NOTHING}')
                found.append((match.start(), days[0]))
        if not found and len(self.rows) > 1:
            found = sorted([(match.start(), self.rows[-1]) for match in LAST.finditer(text)] + [(match.start(), self.rows[0]) for match in FIRST.finditer(text)])
        return found, text

    def _same_day(self, said, stamp):
        moment = seed_input._moment(stamp)
        if moment is None:
            return False
        day = stamp[:10]
        if re.fullmatch(r'\d{4}-\d\d-\d\d', said):
            return said == day
        date = datetime.strptime(day, '%Y-%m-%d') if re.fullmatch(r'\d{4}-\d\d-\d\d', day) else moment
        numbers = [int(number) for number in re.findall(r'\d+', said)]
        return numbers[0] == date.day and (len(numbers) == 1 or numbers[1] == date.year) and re.search(r'[A-Za-z]{3}', re.sub(r'\d+(?:st|nd|rd|th)?|\bof\b', '', said, flags=re.I))[0].casefold() == f'{date:%b}'.casefold()

    # ---- which number

    def _now(self, index, row=None):
        row = self.rows[-1] if row is None else row
        return phrase(self.fields['rows'][row]['values'][index], self.metrics[index]['unit'])

    def _set(self, row, index, value, unit=None):
        metric, old = self.metrics[index], self.fields['rows'][row]['values'][index]
        edits = [{'field': f'rows.{row}.values.{index}', 'value': value}] if value != old else []
        if unit is not None and unit != metric['unit']:
            edits.append({'field': f'metrics.{index}.unit', 'value': unit})
        name = label(metric['name']) + (f' on {self._when(row)}' if len(self.rows) > 1 else '')
        return {'key': f'{row}:{metric["name"]}', 'edits': edits, 'change': {'label': name, 'old': phrase(old, metric['unit']), 'new': phrase(value, unit or metric['unit'])}}

    def _figures(self, part, steps, unclear):
        """Every number in one sentence, each with the figure it belongs to."""
        rows, text = self._rows_named(part)
        words = {translator._stem(word) for word in re.findall(r'[a-z]+', text.casefold())}
        for fact in self.result['facts']:                      # a calculated fact typed back is not a correction
            if len(words) > 3 and words <= {translator._stem(word) for word in re.findall(r'[a-z]+', fact['text'].casefold())}:
                raise _Said(f'{_worked(fact)} It is calculated, so correct the figure it comes from. {NOTHING}')
        named = {at for _, at in rows}
        only = named.pop() if len(named) == 1 else None
        olds = []
        for pattern in OLD:
            for match in pattern.finditer(text):
                olds.append((match.start('old'), match['old'], pattern is OLD[0]))
                daily = re.search(r'(?:/|\b(?:per|a|each|every)\b)\s*day$|\bdaily$', match.group(), re.I)       # "150, not 200 a day": both are a day
                text = _blank(text, *(match.span('old') if pattern is OLD[2] else (match.start(), match.start() + daily.start() if daily else match.end())))
        text = ARROW.sub(lambda match: ' ' * len(match.group()), text)
        if not olds:
            for match in list(WAS.finditer(text)):
                rest = _blank(text, *match.span())
                if re.search(r'\d', rest):
                    olds.append((match.start('old'), match['old'], False))
                    text = rest
        # "every other day", "in 3 days": never taken as a day's sales. With several rows, "on Friday" and "today" name the row.
        plain = re.sub(r'\b(?:on\s+)?(?:today|yesterday|(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b', lambda match: ' ' * len(match.group()), text, flags=re.I) if len(self.rows) > 1 else re.sub(r'\b(?:today|(?:since|as\s+of)\s+last\s+\w+)\b', ' ', text, flags=re.I)
        clauses = [0] + [match.end() for match in translator.CLAUSE.finditer(plain)] + [len(plain)]
        for number in translator.NUMBER.finditer(plain) if self.pack == 'supply_chain' else ():
            about = self._named(next(plain[start:end] for start, end in zip(clauses, clauses[1:]) if number.start() < end))
            if about == {'daily_sales'} and not RELATIVE.search(plain) and not re.match(r'\s*(?:%|per\s?cent)', plain[number.end():], re.I) and translator.period(plain, *number.span()) is None:
                raise _Said(f'The sales are not plainly per day. Type the number for one day, for example “sales 200 units a day”. {NOTHING}')
        text = re.sub(r"\b(?:is|was|are)\s+wrong\b", lambda match: ' ' * len(match.group()), text)
        clean = {match.start(): value for value, match in translator._matches(text)}
        numbers = [match for match in translator.NUMBER.finditer(text)]
        if not numbers:
            if olds and (known := self._of_a_fact(olds[0][1])):
                raise _Said(known)
            raise _Said(f'What should it be instead? Type the right number, for example “the delay is 12 days, not 10”. {NOTHING}' if olds else HELP)
        starts, edges = [0], [0]                               # a break also covers the blanks an old number or a date left behind
        for before, after in zip(numbers, numbers[1:]):
            cut = BREAK.search(text, before.end(), after.start())
            unit = UNIT_AFTER.match(text, before.end())
            starts.append(cut.end() if cut else min(unit.end() if unit else before.end(), after.start()))
            edges.append(cut.end() - len(cut.group().lstrip()) if cut else starts[-1])
        if len({clean.get(number.start()) is None for number in numbers}) == 1 and clean.get(numbers[0].start()) is None and len(numbers) > 1:
            return self._several(text, numbers, only)                      # "10 to 12 days", "between 10 and 12"
        places, owners = [number.start() for number in numbers], []
        for place, old, follows in olds:                       # "12, not 10" belongs to the number before it, "10 should be 12" to the one after it
            before, after = [at for at, start in enumerate(places) if start < place], [at for at, start in enumerate(places) if start > place]
            owners.append((old, before[-1] if before and (follows or not after) else after[0]))
        for at, number in enumerate(numbers):
            end = starts[at + 1] if at + 1 < len(starts) else len(text)
            edge = edges[at + 1] if at + 1 < len(edges) else len(text)
            mine = [old for old, owner in owners if owner == at]
            here = {named for place, named in rows if edges[at] <= place < edge}
            # "It was 12 days" may be about the past, so it is confirmed first.
            sure = clean.get(number.start()) is not None and not re.search(r'\bwas\s*$', text[:number.start()], re.I)
            try:
                steps.append(self._one(text[starts[at]:end], number.start() - starts[at], number.group(), sure, mine[0] if mine else None, here.pop() if len(here) == 1 else only, before=part[:starts[at]]))
            except _Unclear as ask:
                unclear.append(ask.args)
        return [old for _, old, _ in olds]

    def _several(self, text, numbers, row):
        at = self._used(self._named(text))
        if len(at) != 1 or len(self.rows) > 1 and row is None or translator.SPLIT.search(text) or any(_plain_number(number.group()) is None or translator.MAGNITUDE.match(text, number.end()) for number in numbers):
            raise _Said(f'That number is not clear. Write one plain number, for example “delay 12 days”. {NOTHING}')
        steps = [self._set(self.rows[0] if row is None else row, at[0], _plain_number(number.group())) for number in numbers]
        raise _Unclear(f'Which number is right for {label(self.metrics[at[0]]["name"]).lower()}?', '', [(step['change']['new'], [step]) for step in steps])

    def _of_a_fact(self, old):
        """The old number is not a figure of the user's but one that was worked out from them."""
        value = _plain_number(old)
        if any(value == self.fields['rows'][at]['values'][index] for at in self.rows for index in self._used({translator._canonical(metric['name']) for metric in self.metrics})):
            return ''
        fact = next((fact for fact in self.result['facts'] if value in _written(fact['text'])), None)
        return f'{_worked(fact)} It is calculated, so correct the figure it comes from. {NOTHING}' if fact else ''

    def _one(self, scope, place, raw, clean, old, row, before=''):
        """One number with the words around it -> a step, or _Unclear with buttons."""
        after = UNIT_AFTER.match(scope, place + len(raw))
        sign = re.search(r'([$€£¥₹]|\b(?:USD|EUR|INR|GBP|Rs\.?))\s*$', scope[:place], re.I)
        unit = _unit(after[1] if after else sign[1].rstrip('.') if sign else '')
        spoken = IN_UNIT.search(scope)
        if spoken and not unit:                                                                    # "change stock to 900 in units"
            unit = _unit(spoken[1])
        if after and sign and _unit(sign[1].rstrip('.')) != unit:                             # "$250 a day"
            unit = _unit(sign[1].rstrip('.'))
        value = _plain_number(raw)
        big = translator.MAGNITUDE.match(scope, place + len(raw))
        if value is None or big or len(value) > 32:
            raise _Said(f'“{raw}{big.group() if big else ""}” can be read in more than one way. Write the full number in plain digits, for example 1234.5. {NOTHING}')
        if re.match(r'[^\W\d_]', scope[place + len(raw):]) and not after:                       # "1e3", "12x"
            raise _Said(f'“{re.match(r"[^ ,;]+", scope[place:])[0]}” is not a plain number. Write it in digits, for example 12. {NOTHING}')
        old = _plain_number(old) if old else None

        # The figure must be named beside the number. A name in another clause counts only if that clause says nothing else.
        pieces, start = [], 0
        for match in [*BREAK.finditer(scope), None]:
            stop = match.start() if match else len(scope)
            pieces.append((start, scope[start:stop]))
            start = match.end() if match else stop
        at, own = next(((begin, text) for begin, text in pieces if begin <= place <= begin + len(text)), (0, scope))
        names = self._named(own)
        if self.pack == 'supply_chain' and len(names) == 1 and not SECOND.search(own):
            names = self._whose(names, own, before + scope[:at], value)
        if not names:
            names = {name for _, text in pieces if text != own and self._only_names(text) for name in self._named(text)}
        found = self._used(names)
        if len(found) > 1:
            found = [at for at in found if _fits(self.metrics[at], unit)] or found
        asked = phrase(value, _spoken(unit) if unit else '')
        cells = [(at, index) for at in ([row] if row is not None else self.rows) for index in self._used({translator._canonical(metric['name']) for metric in self.metrics})
                 if old is not None and self.fields['rows'][at]['values'][index] == old]

        if names and not found:
            return self._missing(names, value, unit, asked, scope)
        if not found:
            if old is not None:
                if len(cells) == 1 and _fits(self.metrics[cells[0][1]], unit):
                    return self._checked(*cells[0], value, unit, scope, place, raw, clean)
                if not cells and (known := self._of_a_fact(old)):
                    raise _Said(known)
            everything = [index for index, metric in enumerate(self.metrics) if metric['use']]
            fitting = [index for index in everything if _fits(self.metrics[index], unit)]
            if len(fitting) == 1 and (unit and unit == _unit(self.metrics[fitting[0]]['unit']) or len(everything) == 1):
                found = fitting
            else:
                return self._which(cells or fitting or everything, asked, value, row)
        elif len(found) > 1:
            found = [index for index in found if any(cell[1] == index for cell in cells)] if len({cell[1] for cell in cells if cell[1] in found}) == 1 else found
            if len(found) > 1:
                return self._which(found, asked, value, row)
        index = found[0]
        if old is not None and cells and all(cell[1] != index for cell in cells):          # "the stock is 12, not 10" when 10 is the delay
            return self._which([index, *dict.fromkeys(cell[1] for cell in cells)], asked, value, row)
        if row is None:
            if len(self.rows) == 1:
                row = self.rows[0]
            else:
                if translator._canonical(self.metrics[index]['name']) == 'daily_sales' and PER_OTHER.search(scope):
                    raise _Said(f'Sales are needed per day. Type the number for one day. {NOTHING}')
                mine = [cell[0] for cell in cells if cell[1] == index]
                if len(mine) != 1:
                    return self._which_row(mine or self.rows, index, value)
                row = mine[0]
        return self._checked(row, index, value, unit, scope, place, raw, clean)

    def _whose(self, names, own, before, value):
        """Which supplier "takes 6 days" or "costs 20% more" is about, from the supplier that was named last."""
        name, told = next(iter(names)), ' '.join([*self.earlier, before])
        backup, ours = ([match.start() for match in pattern.finditer(told)][-1:] for pattern in (SECOND, OURS))
        about_backup = bool(backup) and (not ours or backup > ours)
        both = re.search(r'\b(?:takes|arriv\w*)\b', own, re.I) and name == 'current_delay'                  # "takes 26 days with the delay"
        if both and not about_backup:
            name, names = 'normal_lead_time', {'normal_lead_time'}
        if name == 'normal_lead_time' and (both or not NORMAL.search(own)):
            if about_backup and not OURS.search(own):
                return {'backup_lead_time'} if SECOND.search(before) else {'backup_lead_time', name}
            late = self._used({'current_delay'})
            index = self._used(names)
            now = _plain_number(self.fields['rows'][self.rows[0]]['values'][index[0]]) if index else None
            in_all = now is not None and Decimal(value) in {Decimal(now) + Decimal(number) for match in translator.NUMBER.finditer(self.text) if (number := _plain_number(match.group()))}      # 26 = 14 + the delay of 12
            if late and index and (in_all or not self.tells_delay) and not re.search(r'\blead[\s-]*time', own, re.I) and len(self.rows) == 1 and _plain_number(self.fields['rows'][self.rows[0]]['values'][late[0]]) not in (None, '0'):
                # The facts say "delivery takes 24 days" for the normal time and the delay together.
                steps = [self._set(self.rows[0], index[0], value)] + ([self._set(self.rows[0], late[0], show(Decimal(value) - Decimal(now)))] if now and Decimal(value) > Decimal(now) else [])
                raise _Unclear(f'Is {value} the normal delivery time{", or the time with the delay" if len(steps) > 1 else ""}?', '', [(f'{step["change"]["label"]}: {step["change"]["old"]} → {step["change"]["new"]}', [step]) for step in steps])
        if name == 'current_delay' and about_backup and not re.search(r'\bdelay\b', own, re.I):
            return {'backup_lead_time', name}
        return names

    def _which(self, places, asked, value, row):
        cells = [cell for place in places for cell in ([place] if isinstance(place, tuple) else [(at, place) for at in (self.rows if row is None else [row])])]
        if len(cells) > MAX_BUTTONS:
            raise _Said(f'Which value should be {asked}? Name the figure and the date, for example “the last {label(self.metrics[cells[0][1]]["name"]).lower()} is {value}”. {NOTHING}')
        raise _Unclear(f'Which one should be {asked}?', '', [(f'{(step := self._set(at, index, value))["change"]["label"]} (now {step["change"]["old"]})', [step]) for at, index in cells])

    def _which_row(self, rows, index, value):
        steps = [(at, self._set(at, index, value)) for at in rows]
        hint = '' if len(steps) <= MAX_BUTTONS else 'For another day, type its date, for example “price on 2 March is 104”.'
        shown = steps if len(steps) <= MAX_BUTTONS else [steps[0], *steps[-(MAX_BUTTONS - 1):]]
        raise _Unclear(f'Which {label(self.metrics[index]["name"]).lower()} should be {phrase(value, self.metrics[index]["unit"])}?', hint, [(f'{self._when(at)} (now {step["change"]["old"]})', [step]) for at, step in shown])

    def _missing(self, names, value, unit, asked, scope):
        """A figure that is not on the list can be added, but only by a tap."""
        if names == {'daily_sales'} and PER_OTHER.search(scope):
            raise _Said(f'Sales are needed per day. Type the number for one day. {NOTHING}')
        name = next(iter(names)) if len(names) == 1 else ''
        shown = label(name) if name else ''
        unused = [at for at, metric in enumerate(self.metrics) if not metric['use'] and translator._canonical(metric['name']) in names]
        if len(unused) == 1 and len(self.rows) == 1 and _fits(self.metrics[unused[0]], unit):
            step = self._set(self.rows[0], unused[0], value)
            step = dict(step, edits=step['edits'] + [{'field': f'metrics.{unused[0]}.use', 'value': True}], change=dict(step['change'], old='left out'))
            raise _Unclear(f'{step["change"]["label"]} is not used now. Use it?', '', [(f'Yes, {step["change"]["new"]}', [step])])
        usual = 'days' if name in DAY_FIGURES else {'daily_sales': 'units/day', 'backup_extra_cost': 'percent'}.get(name)
        if usual and len(self.fields['rows']) == 1 and not unused and len(self.metrics) < seed_input.MAX_METRICS and _fits({'unit': usual}, unit):
            step = {'key': f'{self.rows[0]}:{name}', 'edits': [], 'add': (name, usual, value), 'change': {'label': shown, 'old': '', 'new': phrase(value, usual)}}
            raise _Unclear(f'{shown} is not on the list. Add it?', '', [(f'Yes, {phrase(value, usual)}', [step])])
        raise _Said(f'{shown or "That figure"} is not on the list, so {asked} was not used. {NOTHING}')

    def _checked(self, row, index, value, unit, scope, place, raw, clean):
        """The figure is known. A number that may mean something else (another unit, an estimate, a difference) is asked about."""
        metric, step = self.metrics[index], self._set(row, index, value)
        name, have, now = step['change']['label'][0].lower() + step['change']['label'][1:], metric['unit'], self.fields['rows'][row]['values'][index]
        known = translator._canonical(metric['name'])
        said = UNIT_AFTER.match(scope, place + len(raw))
        if known == 'daily_sales' and (unit == 'units/day' and _BARE_DAY.fullmatch(said[1] if said else '') or unit in ('', 'unit') and not have.endswith('/day') and translator.period(scope, place, place + len(raw)) == 'day'):
            unit = _unit(have) if have.endswith('/day') else 'units/day' if unit or _unit(have) in ('', 'unit') or ' ' in have else _unit(have) + '/day'        # "daily sales are 150", "150 a day"
        if known == 'daily_sales' and unit.endswith('/day') and _unit(have) in ('', re.sub('s?/day$', '', unit)) and len(self.rows) == 1:
            step, metric = self._set(row, index, value, _spoken(unit)), dict(metric, unit=_spoken(unit))         # the list had no period yet
            have = metric['unit']
        other = PER_OTHER.search(scope)
        if other and known == 'daily_sales':
            span = translator.period(scope, place, place + len(raw))
            if span and re.search(rf'\b{span}$', have) and unit in ('', 'unit') and clean:                       # the list is per week too
                return step
            week = (other['unit'] or other['word']).casefold().startswith('week')
            a_day = (re.split(r'\s*/|\s+(?:an?|per|each|every)\s', have)[0] or 'units') + '/day'
            daily = Decimal(value) / 7
            if week and daily == round(daily, 2) and (len(self.rows) == 1 or have.endswith('/day')):
                raise _Unclear('How much is sold a day?', f'Sales are needed per day. It is {step["change"]["old"]} now.', [(f'{(day := self._set(row, index, show(daily), a_day))["change"]["new"]} ({value} ÷ 7)', [day]), ((same := self._set(row, index, value, a_day))['change']['new'], [same])])
            raise _Said(f'Sales are needed per day. Type the number for one day. {NOTHING}')
        if unit == 'percent' and _unit(have) != 'percent' and not RELATIVE.search(scope):
            raise _Said(f'{step["change"]["label"]} is {step["change"]["old"]}, not a percentage. Type the new number. {NOTHING}')
        moved = next((match for match in RELATIVE.finditer(scope) if not re.search(r'\bto\s*[$€£¥₹]?\s?$', scope[:place])
                      and not (known == 'backup_extra_cost' and re.match(r'(?:more|higher|extra)\b', match.group(), re.I)) and not (match.group().casefold().startswith('too') and match.start() < place)), None)
        word, plus = moved['word'] if moved else '', raw.startswith('+') and known != 'backup_extra_cost'
        if (moved or plus) and _plain_number(now) and not (known == 'backup_extra_cost' and CHEAPER.search(scope)):
            down = bool(word) and re.fullmatch(DOWN, word, re.I) or not word and re.search(rf'\b(?:{DOWN})\b', scope, re.I)
            share = unit == 'percent' and _unit(have) != 'percent'
            if share or _fits(metric, unit):
                difference = Decimal(now) * Decimal(value) / 100 if share else Decimal(value)
                result = Decimal(now) + (-difference if down else difference)
                total = self._set(row, index, show(result))
                options = ([] if result < 0 else [(f'{total["change"]["new"]} ({now} {"−" if down else "+"} {value.lstrip("+")}{"%" if share else ""})', [total])]) + ([] if share else [(step['change']['new'], [step])])
                raise _Unclear(f'What should {name} be?', f'It is {step["change"]["old"]} now.', options)
        if known == 'backup_extra_cost' and CHEAPER.search(scope) and not value.startswith('-'):
            less = self._set(row, index, '0' if value == '0' else '-' + value)
            raise _Unclear('Is the backup supplier cheaper or dearer?', '', [(f'{value}% cheaper', [less]), (f'{value}% dearer', [step])])
        if value.startswith('-') and known in (*DAY_FIGURES, 'daily_sales') and known != 'current_delay':
            raise _Said(f'{step["change"]["label"]} cannot be below zero. {NOTHING}')
        if known == 'current_delay' and (value.startswith('-') or translator.NOT_LATE.search(scope)):
            step = self._set(row, index, value.lstrip('-'))
            raise _Unclear('Is the current supplier late?', f'You wrote “{scope.strip()[:80]}”.', [('Not late (0 days)', [self._set(row, index, '0')]), (f'{step["change"]["new"]} late', [step])])
        if not _fits(metric, unit):
            options = [(phrase(show(Decimal(value) * 7), 'days'), [self._set(row, index, show(Decimal(value) * 7))])] if unit == 'week' and _unit(have) == 'day' else []
            if unit in ('hour', 'minute') and _unit(have) == 'day':
                if unit != 'hour' or Decimal(value) % 24:
                    raise _Said(f'{step["change"]["label"]} is in days. Type the number of days. {NOTHING}')
                days = self._set(row, index, show(Decimal(value) / 24))
                raise _Unclear(f'What should {name} be?', f'It is {step["change"]["old"]} now.', [(days['change']['new'], [days])])
            other = self._set(row, index, value, _spoken(unit))
            if not options:
                options.append((step['change']['new'], [step]))
            raise _Unclear(f'What should {name} be?', f'It is in {phrase("", have).strip() or have} now, and you wrote {phrase(value, _spoken(unit))}.', options + [(other['change']['new'], [other])] * (len(self.rows) == 1))      # a unit belongs to every row
        if not clean or not unit and _plain_number(now) not in (None, '0') and abs(Decimal(value)) >= 20 * abs(Decimal(now)):
            raise _Unclear(f'Should {name} be exactly {step["change"]["new"]}?', 'The personas need one exact number.', [(f'Yes, {step["change"]["new"]}', [step])])
        return step

    # ---- questions

    def _explain(self, question):
        facts, said = self.result['facts'], []
        everything = [index for index, metric in enumerate(self.metrics) if metric['use']]
        for match in translator.NUMBER.finditer(DATE.sub(' ', question)):
            value = _plain_number(match.group())
            worked = [_worked(fact) for fact in facts if value in _written(fact['text'])]
            given = [f'{label(self.metrics[index]["name"])} is {self._now(index, at)} in your data.' for at in self.rows for index in everything if self.fields['rows'][at]['values'][index] == value]
            said += (worked + given)[:2] or [f'{match.group()} is not on this list.']
        about = self._used(self._named(question))
        if said:
            if all(text.endswith('is not on this list.') for text in said) and len(about) == 1 and len(self.rows) == 1:
                said.append(f'{label(self.metrics[about[0]]["name"])} is {self._now(about[0])}.')
            return ' '.join(dict.fromkeys(said[:3]))
        if re.search(r'\b(?:accura\w*|trust|reliab\w*|rely|believe|sure)\b', question, re.I):
            return self.result['warning'] or 'This pack was not checked for accuracy.'
        if re.search(r'\bhow\s+(?:long|much\s+time)\b|\bminutes\b', question, re.I) and not re.search(r'\b(?:supplier|deliver\w*|backup|stock|suppl\w+|disruption)\b', question, re.I):
            return 'A run takes about 40 minutes.'
        if re.search(r'\bleft\s+out\b|\bmissing\b|\bnot\s+used\b', question, re.I):
            out = self.result['left_out']
            return f'Left out: {"; ".join(plain_words.unused(item["item"])[:80] for item in out[:3])}{f"; and {len(out) - 3} more" if len(out) > 3 else ""}. The reasons are in Details.' if out else 'Nothing was left out.'
        if re.search(r'\b(?:personas?|votes?|voting|voters?|statement)\b', question, re.I):
            return f'The {self.result["pack"]["personas"]} personas are simulated by one local model. They vote on “{self.fields["statement"]}”'
        if about:
            words = [f'{label(self.metrics[index]["name"])} is {self._now(index)} in your data.' if len(self.rows) == 1 else f'{label(self.metrics[index]["name"])} has {len(self.rows)} values in your data.' for index in about[:3]]
            main = next((fact for fact in facts if fact['text'] == self.result['fact']), None)
            return ' '.join(words + ([_worked(main)] if main and re.match(r'\s*(?:why|how)\b', question, re.I) else []))
        main = next((fact for fact in facts if fact['text'] == self.result['fact']), None)
        if main and re.search(r'\b(?:facts?|calculat\w*|work(?:ed)?\s+out|short|run\s+out|spare|enough)\b', question, re.I):
            return _worked(main)
        return 'I can explain the numbers on this list, for example “why 24 days?”.' if self.pack == 'supply_chain' else 'I can explain the numbers on this list. Ask about one of them.'


def _written(text):
    """The numbers in a calculated fact."""
    return {value for match in translator.NUMBER.finditer(text) if (value := _plain_number(match.group().lstrip('+'))) is not None} \
        | {value.lstrip('-') for match in translator.NUMBER.finditer(text) if (value := _plain_number(match.group())) is not None}


def _worked(fact):
    return f'{fact["text"]} Worked out as: {fact["formula"]}.' + (f' Assumes {fact["assumption"]}.' if fact['assumption'] else '')
