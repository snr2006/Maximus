"""What the user types while "Is this right?" is open: a correction, "undo", or a question.

Plain code reads it; no model and no tool is involved, and the text is only ever data. A change is returned as the same
``edits`` a button carries, so the page applies it and ``core.seed_input`` checks everything again from the start. Whatever
is not plain (which figure, which row, which unit, "about 12", "2 more") comes back as a question with buttons, never as a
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

FILLER = re.compile(r'(?:(?:sorry|oops|actually|hmm+|well|also|and|but|then|so|ok(?:ay)?|please|hi|hey|right)\b[\s,.!:;-]*|(?:no|nope|wait|yes)\s*(?:[,.!:;-]+\s*|$))+', re.I)
SENTENCES = re.compile(r'(?<!\bmax\.)(?<!\bmin\.)(?<!\bapprox\.)(?<!\best\.)(?<!\bca\.)(?<=[.!?])\s+|\s*\n\s*', re.I)
UNDO = re.compile(r'(?:undo|revert|take\s+(?:that|it)\s+back|go\s+back)(?:\s+(?:that|this|it|(?:the|my)\s+last\s+(?:change|one|correction)))?(?:\s*,?\s*please)?[\s.!]*', re.I)
AGREED = re.compile(r"(?:yes|yep|yeah|ok(?:ay)?|go|go\s+ahead|do\s+it|(?:yes\W*)?(?:run|start)(?:\s+(?:it|now|this|the\s+(?:run|personas|vote|simulation)))*|(?:it|that|this|all|everything)?(?:'s|\s+is)?\s*"
                    r"(?:looks?\s+)?(?:good|right|correct|fine))(?:\s+now)?[\s.!]*", re.I)
POLITE = re.compile(r'(?:can|could|would|will)\s+(?:you|we|i)\s+(?:please\s+)?(?=(?:change|make|set|update|correct|fix|use|put|leave|remove|drop|ignore|exclude|undo|add)\b)', re.I)
WRONG = r"(?:wrong|incorrect|off|a\s+mistake|a\s+typo|not\s+(?:right|correct)|different|something\s+else|too\s+\w+)"
ISNT_RIGHT = re.compile(r"\b(?:is|was|are)(?:n't|\s+not)\s+(?:right|correct)\b", re.I)

# ---- the statement
_VOTE = (r"(?:(?:please\s+)?(?:change|set|update|correct|make)\s+)?(?:(?:the|my)\s+)?(?:statement(?:\s+(?:to\s+vote\s+on|being\s+voted\s+on|they\s+vote\s+on))?|what\s+(?:they|the\s+personas)\s+vote\s+on)"
         r"|(?:(?:let|have|make)\s+(?:them|the\s+personas)\s+|(?:they|the\s+personas)\s+(?:should\s+|must\s+)?)?vote\s+on(?:\s+(?:this|the\s+statement))?(?=\s*[:“\"]|\s)")
STATEMENT = re.compile(rf"(?:{_VOTE})\s*(?P<how>should\s+(?:be|say)|must\s+be|to(?:\s+be)?\b|:|=|is\b)?\s*(?P<said>.*)", re.I | re.S)
BEFORE_STATEMENT = re.compile(rf"\s*(?:[,;]|\band\b)\s*(?:and\s+)?(?={_VOTE})", re.I)
# "Change", "keep" or "stop" can be about the list as well as a decision to vote on, so those are asked about.
ABOUT_THE_LIST = re.compile(r'(?:change|increase|reduce|raise|lower|cut|hold|keep|move|stop|start|cancel|replace|we|you|i)\b', re.I)

# ---- figures
_N = r'[$€£¥₹]?\s?[+-]?\d(?:[\d.,]*\d)?'
_UNIT = (r"(?:%|per\s?cent\b|(?:units?|pieces|items|boxes|cases)\s*(?:/|per\b|an?\b)\s*day\b|days?\b|weeks?\b|months?\b|years?\b|hours?\b|minutes?\b|units?\b|(?:US\s+)?dollars?\b|USD\b|rupees?\b|INR\b"
         r"|euros?\b|EUR\b|pounds?\b|GBP\b|kg\b|tonnes?\b|tons?\b|(?:/|per\b|a\b)\s*day\b)")
UNIT_AFTER = re.compile(rf'\s*-?\s*({_UNIT})', re.I)
OLD = (re.compile(rf"(?:\band\s+|\bbut\s+)?(?:\bnot|n't|\binstead\s+of|\brather\s+than|\bno\s+longer|\bused\s+to\s+be)\s+(?:be\s+|at\s+)?(?P<old>{_N})(?:\s*{_UNIT})?", re.I),
       re.compile(rf"\b(?:from|change|replace|correct|update)\s+(?:the\s+)?(?P<old>{_N})(?:\s*{_UNIT})?\s*(?:to|with|by|into|->|=>|→)\s*(?={_N})", re.I),
       re.compile(rf"(?P<old>{_N})(?=(?:\s*{_UNIT})?[\w\s]{{0,20}}?\s*(?:\bshould\s+(?:be|read|say)\b|\bmust\s+be\b|\bneeds\s+to\s+be\b|->|=>|→|\bis\s+(?:wrong|incorrect|really|actually)\b))", re.I))
WAS = re.compile(rf'\bwas\s+(?P<old>{_N})(?:\s*{_UNIT})?', re.I)
ARROW = re.compile(r'->|=>|→')
BREAK = re.compile(r'\s*(?:[,;](?!\d)|\band\b|\bbut\b|\bwhile\b)\s*', re.I)
MONTH = r'(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)'
DATE = re.compile(rf'\b(?:\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{MONTH}|{MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?)\b(?:,?\s+\d{{4}}\b)?|\b\d{{4}}-\d\d-\d\d\b', re.I)
ROW = re.compile(r'\brow\s+(\d{1,3})\b', re.I)
LAST = re.compile(r'\b(?:last|latest|newest|most\s+recent|final|current)\b(?!\s+(?:year|month|week|quarter|supplier))', re.I)
FIRST = re.compile(r'\b(?:first|oldest|earliest|starting|opening)\b', re.I)
LEAVE = re.compile(r"(?:leave|remove|drop|ignore|exclude|delete|skip|forget|take)\b|(?:don't|do\s+not)\s+(?:use|include|send|count)\b", re.I)
BRING = re.compile(r'(?:add|include|use|bring|put|tick)\b', re.I)
IN_UNIT = re.compile(rf'\b(?:in|measured\s+in)\s+({_UNIT})', re.I)
UP, DOWN = r'more|longer|higher|extra|additional|another|add|increase|raise|extend|plus', r'less|fewer|shorter|lower|subtract|decrease|reduce|cut|shorten|minus'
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
          'daily_sales': re.compile(r'\b(?:sales|sell|selling|sold|demand|daily)\b|(?:\b(?:units?|pieces|items)\s*(?:/|per\b|an?\b)|\bper\b|\d\s+a\b)\s*day\b', re.I),
          'days_of_supply': re.compile(r'\b(?:supply|supplies|reserves?|provisions)\b', re.I),
          'disruption_days': re.compile(r'\b(?:disruptions?|outage|interruption|closure|blockade)\b', re.I),
          'price': re.compile(r'\b(?:prices?|closed?|closing)\b', re.I)}


def read(payload):
    """One typed message -> ``change`` (edits to apply), ``ask`` (a question with buttons), ``answer`` or ``undo``."""
    text = payload.get('text')
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or any(ord(char) < 32 and char not in '\n\t\r' for char in text):
        raise SeedError(f'Type a correction of at most {MAX_TEXT} characters.')
    result = seed_input.prepare(payload.get('fields'))
    return _Message(result, text.replace('\u2019', "'").replace('\r', '\n')).read()


class _Unclear(Exception):
    """Holds (question, hint, options): this part needs a tap. An option is (label, [step, ...])."""


class _Said(Exception):
    """A plain answer; nothing changes."""


def _answer(text):
    return {'kind': 'answer', 'text': text}


def _unit(text):
    folded = ' '.join(text.casefold().split())
    if re.fullmatch(r'(?:/|per|a)\s*day', folded):
        return 'units/day'
    folded = translator._spelling(re.sub(r'\s*(?:/|\bper\b|\ban?\b)\s*(?=day)', '/', folded))
    folded = 'percent' if folded in ('%', 'per cent') else folded
    plain = folded if folded == 'units/day' else re.sub(r's(?=$|/)', '', folded)
    return MONEY.get(plain, plain)


def _fits(metric, said):
    """Whether a unit the user wrote is the unit this figure already has. No unit written always fits."""
    have = _unit(metric['unit'])
    return not said or said == have or said == 'unit' and have.endswith('/day')


def _spoken(unit):
    """The unit as it is stored for a figure."""
    return {'day': 'days', 'percent': 'percent', 'units/day': 'units/day', 'usd': 'USD', 'eur': 'EUR', 'inr': 'INR', 'gbp': 'GBP', 'kg': 'kg'}.get(unit, unit + 's')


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
        self.pack, self.metrics = self.fields['pack'], self.fields['metrics']
        self.rows = [at for at, row in enumerate(self.fields['rows']) if row['use']]
        if len(self.rows) > 1:
            self.rows.sort(key=lambda at: seed_input._moment(self.fields['rows'][at]['timestamp']) or datetime.max)

    # ---- the order in which a message is understood

    def read(self):
        parts = [part for part in (FILLER.sub('', ISNT_RIGHT.sub('is wrong', part), count=1) if FILLER.match(part) else ISNT_RIGHT.sub('is wrong', part)
                                   for raw in SENTENCES.split(self.text) for part in BEFORE_STATEMENT.split(raw)) if part.strip(' .!,')]
        whole = FILLER.sub('', self.text.strip(), count=1) if FILLER.match(self.text.strip()) else self.text.strip()
        whole = POLITE.sub('', whole)
        if UNDO.fullmatch(whole.rstrip('? ')):
            return {'kind': 'undo'}
        if AGREED.fullmatch(self.text.strip()) or AGREED.fullmatch(whole):
            return _answer(START)
        if not parts:
            return _answer(HELP)
        polite = [POLITE.sub('', part).rstrip('? ') if POLITE.match(part) else part for part in parts]
        questions = [part for part, asked in zip(polite, parts) if self._question(part, asked)]
        if questions:
            also = ' I only answered the question. To change something, type the correction on its own.' if len(questions) < len(parts) else f' {NOTHING}'
            return _answer(' '.join(dict.fromkeys(self._explain(part) for part in questions)) + also)
        try:
            return self._changes(self._joined(polite))
        except _Said as said:
            return _answer(str(said))

    def _question(self, part, asked):
        if part != asked or STATEMENT.fullmatch(part):
            return False
        return part.rstrip(' .!"”').endswith('?') or bool(ASKS.match(part)) and not re.match(r"(?:do\s+not|don't|should\s+be|would\s+be|will\s+be)\b", part, re.I)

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
            fields = deepcopy(self.fields)
            for edit in edits:
                *path, last = [int(part) if part.isdigit() else part for part in edit['field'].split('.')]
                place = fields
                for part in path:
                    place = place[part]
                place[last] = edit['value']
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
        told = '; '.join(f'{change["label"]} is now “{change["new"]}”' if change['key'] == 'statement' else f'{change["label"]}: {change["old"] or "added"} → {change["new"]}' for change in changes)
        return {'edits': edits, 'changes': changes, 'note': f'{told}{"" if told.endswith(".") else "."} Type “undo” to take it back.'}

    # ---- one sentence

    def _part(self, part, steps, unclear):
        said = STATEMENT.fullmatch(part)
        if said:
            steps.append(self._statement(said['said'], said['how']))
            return
        if part in SUGGESTED:
            steps.append(self._vote(part))
            return
        if not re.search(r'\d', part) or LEAVE.match(part) and not re.search(r'\d', self._rows_named(part)[1]):
            steps += self._without_number(part)
            return
        self._figures(part, steps, unclear)

    # ---- the statement being voted on

    def _vote(self, text):
        return {'key': 'statement', 'edits': [{'field': 'statement', 'value': text}],
                'change': {'label': 'The statement', 'old': self.fields['statement'], 'new': text}}

    def _offer(self, question, first=()):
        texts = [*first, *(item for item in self.result['suggested'] if item != self.fields['statement'] and item not in first)]
        raise _Unclear(question, 'They can only support or oppose it, so it must be a statement.', [(text, [self._vote(text)]) for text in texts])

    def _statement(self, text, how):
        ask = 'What should the personas vote on?'
        old = re.search(r',?\s*(?:and\s+)?\b(?:not|instead\s+of|rather\s+than)\s+(.+)$', text, re.I | re.S)
        if old and re.sub(r'\W+', ' ', old[1]).strip().casefold() in re.sub(r'\W+', ' ', self.fields['statement']).casefold():
            text = text[:old.start()]
        text = ' '.join(text.split()).strip(' “”"\'')
        if text.endswith('?'):
            self._offer(ask, [item for item in plain_words.suggestions(self.pack, text) if item not in plain_words.STATEMENTS.get(self.pack, ())])
        if len(text.split()) < 2 or re.search(rf'\b{WRONG}\b', text, re.I) and not DECISION.match(text):
            self._offer(ask)
        text = text[0].upper() + text[1:] + ('' if text[-1] in '.!' else '.')
        if len(text) > seed_input.MAX_STATEMENT:
            raise _Said(f'The statement is longer than {seed_input.MAX_STATEMENT} characters. {NOTHING}')
        if re.search(r'(?:,|;|\band\b)[^,;]*\d', text) and self._named(re.split(r',|;|\band\b', text, maxsplit=1)[1]):
            raise _Said(f'Type the statement and the figures as separate sentences. {NOTHING}')
        if (how or '').casefold() == 'is' and not DECISION.match(text):
            self._offer(f'Should the personas vote on “{text}”?', [text])
        return self._vote(text)

    # ---- sentences without a number

    def _without_number(self, part):
        named = self._named(part)
        if LEAVE.match(part) or re.match(r'leave\b.*\bout\b', part, re.I):
            return self._leave(part)
        if BRING.match(part) and (back := self._unticked(part)):
            return [self._tick(at, True) for at in back]
        unit = IN_UNIT.search(part)
        if unit and len(named) == 1 and len(self.rows) == 1 and (at := self._used(named)):
            at, row = at[0], self.rows[0]
            return [self._set(row, at, self.fields['rows'][row]['values'][at], _spoken(_unit(unit[1])))]
        if self._names(part) == {'current_delay'} and re.search(r"\b(?:no|not|isn't|without|never)\b", part, re.I) and (at := self._used({'current_delay'})) and len(self.rows) == 1:
            raise _Unclear('Is the current supplier not late at all?', '', [('Yes, the delay is 0 days', [self._set(self.rows[0], at[0], '0')])])
        if WORDS_FOR_NUMBERS.search(part):
            raise _Said(f'Write the number in digits, for example 12. {NOTHING}')
        if DECISION.match(part) and len(part.split()) > 2 and not (named and ABOUT_THE_LIST.match(part)):
            text = part.strip(' “”"')
            text = text[0].upper() + text[1:] + ('' if text[-1] in '.!' else '.')
            if len(text) <= seed_input.MAX_STATEMENT:
                if ABOUT_THE_LIST.match(part):
                    self._offer(f'Should the personas vote on “{text}”?', [text])
                return [self._vote(text)]
        if named and (at := self._used(named)):
            shown = ', '.join(f'{label(self.metrics[index]["name"]).lower()} is {self._now(index)}' for index in at)
            raise _Said(f'On the list, {shown}. Type the right number, for example “{label(self.metrics[at[0]]["name"]).lower()} 12”. {NOTHING}')
        raise _Said(HELP)

    def _leave(self, part):
        rows, text = self._rows_named(part)
        if len({at for _, at in rows}) == 1 and not self._named(text):
            row = rows[0][1]
            if len(self.rows) < 2:
                raise _Said(f'At least one row is needed. {NOTHING}')
            return [{'key': f'row {row}', 'edits': [{'field': f'rows.{row}.use', 'value': False}], 'change': {'label': f'Row {self._when(row)}', 'old': 'used', 'new': 'left out'}}]
        steps = []
        for piece in BREAK.split(part):
            at = self._used(self._named(piece))
            if len(at) > 1:
                raise _Unclear('Which one should be left out?', '', [(f'{label(self.metrics[index]["name"])}: {self._now(index)}', [self._tick(index, False)]) for index in at])
            steps += [self._tick(index, False) for index in at]
        if not steps:
            raise _Said(HELP)
        if len(steps) >= sum(metric['use'] for metric in self.metrics):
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
        elif late or EARLY.search(text):
            found.add('current_delay')
        elif _COST.search(text) and not found:
            found.add('backup_extra_cost')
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
        longer = {name for name, size in others.items() if size > 1}
        return longer or set(others) | self._names(text)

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
        named = {at for _, at in rows}
        only = named.pop() if len(named) == 1 else None
        olds = []
        for pattern in OLD:
            for match in pattern.finditer(text):
                olds.append((match.start('old'), match['old']))
                text = _blank(text, *(match.span('old') if pattern is OLD[2] else match.span()))
        text = ARROW.sub(lambda match: ' ' * len(match.group()), text)
        if not olds:
            for match in list(WAS.finditer(text)):
                rest = _blank(text, *match.span())
                if re.search(r'\d', rest):
                    olds.append((match.start('old'), match['old']))
                    text = rest
        text = re.sub(r"\b(?:is|was|are)\s+wrong\b", lambda match: ' ' * len(match.group()), text)
        clean = {match.start(): value for value, match in translator._matches(text)}
        numbers = [match for match in translator.NUMBER.finditer(text)]
        if not numbers:
            if olds and (known := self._of_a_fact(olds[0][1])):
                raise _Said(known)
            raise _Said(f'What should it be instead? Type the right number, for example “the delay is 12 days, not 10”. {NOTHING}' if olds else HELP)
        starts = [0]
        for before, after in zip(numbers, numbers[1:]):
            cut = BREAK.search(text, before.end(), after.start())
            unit = UNIT_AFTER.match(text, before.end())
            starts.append(cut.end() if cut else min(unit.end() if unit else before.end(), after.start()))
        if len({clean.get(number.start()) is None for number in numbers}) == 1 and clean.get(numbers[0].start()) is None and len(numbers) > 1:
            return self._several(text, numbers, only)                      # "10 to 12 days", "between 10 and 12"
        for at, number in enumerate(numbers):
            end = starts[at + 1] if at + 1 < len(starts) else len(text)
            mine = [old for place, old in olds if starts[at] <= place < end]
            here = {named for place, named in rows if starts[at] <= place < end}
            # "It was 12 days" may be about the past, so it is confirmed first.
            sure = clean.get(number.start()) is not None and not re.search(r'\bwas\s*$', text[:number.start()], re.I)
            try:
                steps.append(self._one(text[starts[at]:end], number.start() - starts[at], number.group(), sure, mine[0] if mine else None, here.pop() if len(here) == 1 else only))
            except _Unclear as ask:
                unclear.append(ask.args)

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

    def _one(self, scope, place, raw, clean, old, row):
        """One number with the words around it -> a step, or _Unclear with buttons."""
        after = UNIT_AFTER.match(scope, place + len(raw))
        before = re.search(r'([$€£¥₹]|\b(?:USD|EUR|INR|GBP|Rs\.?))\s*$', scope[:place], re.I)
        unit = _unit(after[1] if after else before[1].rstrip('.') if before else '')
        value = _plain_number(raw)
        big = translator.MAGNITUDE.match(scope, place + len(raw))
        if value is None or big or len(value) > 32:
            raise _Said(f'“{raw}{big.group() if big else ""}” can be read in more than one way. Write the full number in plain digits, for example 1234.5. {NOTHING}')
        old = _plain_number(old) if old else None

        # The figure must be named beside the number. A name in another clause counts only if that clause says nothing else.
        pieces, start = [], 0
        for match in [*BREAK.finditer(scope), None]:
            stop = match.start() if match else len(scope)
            pieces.append((start, scope[start:stop]))
            start = match.end() if match else stop
        own = next((text for begin, text in pieces if begin <= place <= begin + len(text)), scope)
        names = self._named(own)
        if not names:
            names = {name for _, text in pieces if text != own and self._only_names(text) for name in self._named(text)}
        found = self._used(names)
        if len(found) > 1:
            found = [at for at in found if _fits(self.metrics[at], unit)] or found
        asked = phrase(value, _spoken(unit) if unit else '')
        cells = [(at, index) for at in ([row] if row is not None else self.rows) for index in self._used({translator._canonical(metric['name']) for metric in self.metrics})
                 if old is not None and self.fields['rows'][at]['values'][index] == old]

        if names and not found:
            return self._missing(names, value, unit, asked)
        if not found:
            if old is not None:
                if len(cells) == 1 and _fits(self.metrics[cells[0][1]], unit):
                    return self._checked(*cells[0], value, unit, scope, place, raw, clean)
                if not cells and (known := self._of_a_fact(old)):
                    raise _Said(known)
            everything = [index for index, metric in enumerate(self.metrics) if metric['use']]
            fitting = [index for index in everything if _fits(self.metrics[index], unit)]
            if len(fitting) == 1 and (unit or len(everything) == 1):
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
                mine = [cell[0] for cell in cells if cell[1] == index]
                if len(mine) != 1:
                    return self._which_row(mine or self.rows, index, value)
                row = mine[0]
        return self._checked(row, index, value, unit, scope, place, raw, clean)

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

    def _missing(self, names, value, unit, asked):
        """A figure that is not on the list can be added, but only by a tap."""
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
        moved = next((match for match in RELATIVE.finditer(scope) if not re.search(r'\bto\s*[$€£¥₹]?\s?$', scope[:place])
                      and not (known == 'backup_extra_cost' and re.match(r'(?:more|higher|extra)\b', match.group(), re.I))), None)
        word = moved['word'] if moved else ''
        if moved and not (known == 'backup_extra_cost' and CHEAPER.search(scope)):
            down = bool(word) and re.fullmatch(DOWN, word, re.I) or not word and re.search(rf'\b(?:{DOWN})\b', scope, re.I)
            share = unit == 'percent' and _unit(have) != 'percent'
            if share or _fits(metric, unit):
                difference = Decimal(now) * Decimal(value) / 100 if share else Decimal(value)
                total = self._set(row, index, show(Decimal(now) + (-difference if down else difference)))
                options = [(f'{total["change"]["new"]} ({now} {"−" if down else "+"} {value}{"%" if share else ""})', [total])] + ([] if share else [(step['change']['new'], [step])])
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
            other = self._set(row, index, value, _spoken(unit))
            if not options:
                options.append((step['change']['new'], [step]))
            raise _Unclear(f'What should {name} be?', f'It is in {phrase("", have).strip() or have} now, and you wrote {phrase(value, _spoken(unit))}.', options + [(other['change']['new'], [other])] * (len(self.rows) == 1))      # a unit belongs to every row
        if not clean:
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
            return 'A run takes about 30 minutes.'
        if re.search(r'\bleft\s+out\b|\bmissing\b|\bnot\s+used\b', question, re.I):
            out = self.result['left_out']
            return f'Left out: {"; ".join(item["item"][:80] for item in out[:3])}{f"; and {len(out) - 3} more" if len(out) > 3 else ""}. The reasons are in Details.' if out else 'Nothing was left out.'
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
