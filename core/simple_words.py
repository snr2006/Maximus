"""The "In simple words" box: at most four plain lines and one last line, above a card or a result.

Plain code, never the model: every number is read from a calculated fact, the user's own figures or the vote counts. It is worked
out again each time something is shown (``core.swarm_jobs``), so nothing of it is saved, sent to Chat or seen by a persona, and
results that were saved earlier have it too. What is missing is left out. What cannot be read for certain gives no line, and a
fault gives no box: it must never cost the user a finished run.
"""
from decimal import Decimal
import logging
import re

from core import plain_words, what_if
from core.calculator import NAMES, show
from core.pack_runs import quoted
from core.plain_words import label, phrase
from core.seed_input import NUMBER_WORDS, ONLY_FIGURES

LOG = logging.getLogger(__name__)
TITLE = 'In simple words'
END = 'This is help for thinking, not a final decision.'
TRUST = 'Trust the facts, not the votes.'
WHO = 'personas (AI advisers)'
NO_ANSWER = 'So there is no answer here. You can run it again.'
MAX_LINES = 4
USUAL_COST = 35                       # percent; the labelled scenarios go no further
CLEAR = Decimal('0.6')                # fewer than 60% of the usable answers on one side is called split
SYMBOL = r'[$€£¥₹]'
LONG = 90                             # a longer decision is not repeated


def result(doc):
    """The box for a finished, half-finished or saved result, or None when there is nothing to say."""
    return _guarded(_result, doc, END)


def stopped(state):
    """The box for a run that has no result to show."""
    words = {'cancelled': 'You cancelled this run, so there is no answer.', 'failed': 'This run failed, so there is no answer.'}.get(state)
    return words and _box([words], END)


def on_card(body):
    """The card with its box (the calculated facts only, no votes) and with what was not used, in plain words."""
    ready = not body.get('missing', True)
    return dict(body, simple=_guarded(_card, body, '') if ready else None, not_used=_not_used(body) if ready else None)


def _box(lines, end):
    return {'title': TITLE, 'lines': lines[:MAX_LINES], 'end': end} if lines else None


def _guarded(write, doc, end):
    try:
        return _box([line for line in write(doc) if line], end)
    except Exception as error:                                 # noqa: BLE001 - see the top of this file
        LOG.warning('The lines in simple words could not be written (%s)', type(error).__name__)
        return None


def _card(body):
    if body.get('what_if'):
        halves = body, body['then']
        return [*_two_facts(*halves, _changes(body)), _two_limits(*halves)]
    return [*_facts(body), _limit(body)]


def _result(doc):
    mode, status = doc.get('mode'), doc['status']
    if status == 'failed':
        return stopped('failed')['lines']
    if mode == 'what_if':
        return _what_if(doc)
    if status != 'complete':
        total = doc['reviewers'] if mode == 'plan' else doc['personas']
        return [f'This run did not finish: {doc["unavailable"]} of {total} {WHO} did not answer.', NO_ANSWER]
    if mode == 'plan':
        return [*_facts(doc), _reviews(doc), _warned(doc) or _limit(doc)]
    votes = doc['votes']
    side = _side_of(votes, doc['personas'], doc['result'])
    why = _wrong(doc, side)
    return [*_facts(doc), _voted(doc, side), f'This goes against the facts: {why}. {TRUST}' if why else _limit(doc)]


# ---- numbers and words

def _number(value):
    """1234.5 as "1,234.5"."""
    whole, dot, rest = show(Decimal(value)).partition('.')
    return re.sub(r'(?<=\d)(?=(?:\d{3})+\Z)', ',', whole) + dot + rest


def _days(value):
    return f'{_number(value)} day{"" if Decimal(value) == 1 else "s"}'


def _money(value, unit):
    return phrase(_number(value), unit)


def _fact(half, key):
    return next((fact for fact in half.get('facts') or () if fact['id'] == key), None)


def _cover(half, key):
    """(days there are, days needed, days left) of a calculated fact, or None. Days left are negative when it runs out."""
    fact = _fact(half, key)
    if fact is None:
        return None
    return tuple(Decimal(part) for part in re.fullmatch(r'(\S+) days of (?:stock|supply) − (\S+) days (?:to wait|of disruption) = (\S+)', fact['formula']).groups())


def _missed(half, key):
    """ " and miss 600 sales", or nothing when that was not calculated."""
    fact = _fact(half, key + '_units')
    if fact is None:
        return ''
    number, unit = re.search(r': (\S+) (.+?) of demand cannot be met', fact['text']).groups()
    if not Decimal(number):
        return ''
    return f' and miss {_number(number)} ' + ('sale' + 's' * (number != '1') if unit in ('unit', 'units') else f'{unit} of sales')


def _change(half, key):
    """(from, to, percent, unit) of a calculated price change, or None. There is no percentage from a price of zero."""
    fact = _fact(half, key)
    if fact is None:
        return None
    last, first = re.match(r'(\S+) − (\S+) = ', fact['formula']).groups()
    unit, percent = re.search(r': -?[\d.]+ (.+?)(?: \((-?[\d.]+)%\))?\.\Z', fact['text']).groups()
    return Decimal(first), Decimal(last), percent and Decimal(percent), unit


def _moved(change):
    """ "went down from 100 to 97 USD", and how much that is."""
    first, last, percent, unit = change
    share = '' if percent is None else ' (less than 0.1%)' if not percent else f' ({_number(abs(percent))}%)'
    return f'went {"up" if last > first else "down"} from {_money(first, unit) if re.fullmatch(SYMBOL, unit) else _number(first)} to {_money(last, unit)}', share


def _price(half):
    """What the user calls the price: "price", "share price"."""
    name = label(_fact(half, 'change')['text'].partition(' change, ')[0]).lower()
    return 'closing price' if name == 'close' else name


# ---- the facts

def _facts(half):
    """One line for each of the main facts, in the order they matter."""
    if stock := _cover(half, 'current'):
        have, wait, left = stock
        yield 'Your stock runs out on the day the delivery from your current supplier arrives.' if not left else (
            f'Your stock lasts {_days(have)}, {"but" if left < 0 else "and"} the delivery from your current supplier takes {_days(wait)}. '
            + (f"You'll run out {_days(-left)} before it arrives{_missed(half, 'current')}." if left < 0 else f"You'll have {_days(left)} of stock left when it arrives."))
    elif wait := _fact(half, 'wait'):
        yield f'The delivery from your current supplier takes {_days(wait["formula"].rsplit("= ", 1)[1])}.'
    if stock := _cover(half, 'backup'):
        _, wait, left = stock
        yield f'The backup supplier takes {_days(wait)}. ' + ("You'd run out on the day that delivery arrives." if not left else f"You'd have {_days(left)} of stock left." if left > 0
                                                              else f"You'd run out {_days(-left)} before that delivery arrives{_missed(half, 'backup')}.")
    if _cover(half, 'cover'):
        yield _supplies(half)
    if _change(half, 'change'):
        yield _over_time(half)
        if _change(half, 'last_change'):
            yield _latest(half)


def _supplies(half):
    have, need, left = _cover(half, 'cover')
    return 'Your supplies run out on the day the disruption ends.' if not left else (
        f'Your supplies last {_days(have)}, {"but" if left < 0 else "and"} the disruption lasts {_days(need)}. '
        + (f"You'll run out {_days(-left)} before it ends." if left < 0 else f"You'll have {_days(left)} of supplies left when it ends."))


def _latest(half):
    first, last, _, unit = found = _change(half, 'last_change')
    words, share = _moved(found)
    return f'In the latest change it stayed at {_money(last, unit)}.' if first == last else f'The latest change was {words.removeprefix("went ").replace(" from", ", from")}{share}.'


def _over_time(half):
    change = _change(half, 'change')
    words, share = _moved(change)
    return f'The {_price(half)} is the same at the start and at the end of your data, {_money(change[1], change[3])}.' if change[0] == change[1] else f'Over the dates in your data, the {_price(half)} {words}{share}.'


def _is(name):
    return 'are' if re.search(r'(?<![siu])(?<!\bga)s\Z', name, re.I) else 'is'


def _changes(doc):
    """What the What if changes: ``said`` is "the disruption is 60 days", ``after`` starts the line with the change and ``event`` points back at it."""
    found = doc['tool']['changes']
    told = doc['changes'] if 'changes' in doc else what_if.summary(doc, found)
    many = sum(row['use'] for row in doc['fields']['rows']) > 1
    late = len(found) == 1 and not many and found[0]['name'].casefold() in NAMES['delay']
    was = late and doc['fields']['rows'][found[0]['row']]['values'][[metric['name'] for metric in doc['fields']['metrics']].index(found[0]['name'])]
    now, then = (Decimal(was), Decimal(found[0]['value'])) if late else (None, None)

    def said(item):
        name = item['label'][:1].lower() + item['label'][1:]
        value = re.sub(rf'\A({SYMBOL}?)(\d+(?:\.\d+)?)(?![\d.,])', lambda match: match[1] + _number(match[2]), item['then'])
        return f'{"" if name == "sales" else "the "}{name} {_is(name)} {value}'
    words = ' and '.join(said(item) for item in told)
    after = 'If ' + (words if not late or then < 0 else 'your current supplier is ' + (f'{_days(then)} late' if then else 'on time'))
    return {'late': late and then >= 0, 'now': now, 'then': then, 'said': words, 'after': after,
            'event': ('the delay happens', 'if the delay happens') if late and then > max(now, 0) else ('that happens', f'if {said(told[0])}' if len(told) == 1 else 'with the changes')}


def _two_facts(now, then, change):
    """The fact that the change moves, for now and with the change."""
    on_time = change['late'] and change['now'] == 0
    start = 'If your current supplier is on time' if on_time else 'As things are now'
    after = change['after']

    def stock(half, prompt):
        _, _, left = _cover(half, 'current')
        if left > 0:
            return f"{prompt}, you'll have {_days(left)} of stock left when the delivery arrives." if not prompt.endswith('on time') else f"{prompt}, you won't run out. You'll have {_days(left)} of stock left when the delivery arrives."
        return f'{prompt}, your stock runs out on the day the delivery arrives.' if not left else f"{prompt}, you'll run out {_days(-left)} before the delivery arrives{_missed(half, 'current')}."

    def backup(half, prompt):
        _, _, left = _cover(half, 'backup')
        return f'{prompt}, the backup supplier leaves you with {_days(left)} of stock.' if left > 0 else f'{prompt}, your stock runs out on the day the backup delivery arrives.' if not left \
            else f"{prompt}, you'd run out {_days(-left)} before the backup delivery arrives{_missed(half, 'backup')}."

    def supplies(half, prompt):
        _, _, left = _cover(half, 'cover')
        if prompt == start:
            return f'{prompt}, y{_supplies(half)[1:]}'
        return f"{prompt}, you'll have {_days(left)} of supplies left when the disruption ends." if left > 0 else f'{prompt}, your supplies run out on the day the disruption ends.' if not left \
            else f"{prompt}, you'll run out {_days(-left)} before it ends." if 'disruption' in prompt else f"{prompt}, you'll run out {_days(-left)} before the disruption ends."

    def price(half, prompt):
        if prompt == start:
            return _over_time(half)
        first, last, _, unit = found = _change(half, 'change')
        words, share = _moved(found)
        return f'{prompt}, it is the same at the start and at the end of your data, {_money(last, unit)}.' if first == last else f'{prompt}, it {words}{share}.'

    def latest(half, prompt):
        said = _latest(half)
        return said if prompt == start else f'{prompt}, {said[:1].lower()}{said[1:]}'

    def wait(half, prompt):
        return f'{prompt}, the delivery {"from your current supplier " if "supplier" not in prompt else ""}takes {_days(_fact(half, "wait")["formula"].rsplit("= ", 1)[1])}.'
    ways = [(key, write) for key, write in (('current', stock), ('backup', backup), ('cover', supplies), ('change', price), ('last_change', latest), ('wait', wait)) if _fact(now, key) or _fact(then, key)]
    if not ways:
        return []

    def told(half, key):
        return [(fact['text'], fact['formula']) for fact in half['facts'] if fact['id'] in (key, key + '_units')]
    key, write = next((way for way in ways if told(now, way[0]) != told(then, way[0])), ways[0])
    if told(now, key) != told(then, key):
        return [write(half, prompt) for half, prompt in ((now, start), (then, after)) if _fact(half, key)]          # a half without this fact has no line
    same = [fact['text'] for fact in now['facts']] == [fact['text'] for fact in then['facts']]
    return [write(now, start)] + [f'{after}, these facts stay the same.'] * same


# ---- the limit, only where the figures give an exact one

def _figure(half, role):
    """The newest value of one figure, or None."""
    found = [Decimal(value) for metric, value in zip(half['data']['metrics'], half['data']['rows'][-1]['values']) if metric['name'].casefold() in NAMES[role]]
    return found[0] if len(found) == 1 else None


def _limit(half, today=None):
    """The point where the main fact turns over, with every other figure as it is. ``today`` is the half that holds today's delay, when the delay is what changes."""
    if (supplies := _cover(half, 'cover')) and supplies[2] > 0:
        return f'Watch for: a disruption of more than {_days(supplies[0])}. Then you run out of supplies.'
    stock, backup = _cover(half, 'current'), _cover(half, 'backup')
    if stock and stock[2] > 0:
        delay = _figure(half, 'delay')
        most = delay + stock[2] if delay is not None else -1
        late = _figure(today or half, 'delay')
        if today is None and late is not None and late > 0:
            return f'Watch for: the delay getting more than {_days(stock[2])} longer. Then you run out of stock.'
        now = f' (it is {_days(late)} now)' if late is not None and late > 0 else ''
        return f'Watch for: a delay of more than {_days(most)}{now}. Then you run out of stock.' if most > 0 else 'Watch for: any delay. Then you run out of stock.' if most == 0 else ''
    return f'Watch for: a backup delivery that takes more than {_days(backup[0])}. Then you run out of stock with that supplier too.' if stock and stock[2] < 0 and backup and backup[2] > 0 else ''


def _two_limits(now, then):
    """The same for a What if. When two of the figures that count differ, there is no single limit."""
    moved = [role for role in ('stock', 'lead', 'delay', 'backup', 'supply', 'disruption') if _figure(now, role) != _figure(then, role)]
    if len(moved) > 1:
        return ''
    role = moved[0] if moved else ''
    lasts = next((half for half in (now, then) if (found := _cover(half, 'current') or _cover(half, 'cover')) and found[2] > 0), None)
    if role in ('stock', 'lead', 'supply'):
        if lasts is None:
            return ''
        if role == 'lead':
            most = _figure(now, 'stock') - _figure(now, 'delay')
            return f'Watch for: a normal delivery time of more than {_days(most)}. Then you run out of stock.' if most > 0 else ''
        _, need, _ = _cover(now, 'current' if role == 'stock' else 'cover')
        return f'Watch for: less than {_days(need)} of {"stock. Then you run out before the delivery arrives" if role == "stock" else "supplies. Then you run out before the disruption ends"}.' if need > 0 else ''
    today = now if role == 'delay' else None
    return _limit(lasts or now, today) or _limit(then, today)


# ---- what the facts say about the decision

_NOT = r"(?:do\s+not|don't|never)\s+"
_BACKUP = r"(?:(?:switch|change|move)\s+to|use|choose|order\s+from|buy\s+from|go\s+with)\s+(?:the|our|a)\s+backup(?:\s+supplier)?(?:\s+(?:now|today|immediately|instead|for\s+(?:the\s+next|this)\s+order|to\s+avoid\s+running\s+out(?:\s+of\s+stock)?))*"
_OURS = r"(?:(?:stay|stick|keep\s+going)\s+with|keep|use|wait\s+for)\s+(?:the|our)\s+current\s+supplier(?:'s\s+delivery)?(?:\s+(?:for\s+(?:now|the\s+next\s+order)|now))?"
_WE = r"(?:(?:we|i)\s+(?:should|will|must|need\s+to|want\s+to)\s+|please\s+|let's\s+)?"
_STOCK, _SUPPLIES, _PRICE = r"(?:the|our)\s+stock", r"(?:the|our)\s+supplies", r"the\s+price"
_CURRENT = r"the\s+(?:current\s+supplier\s+delivers|current\s+supplier's\s+delivery\s+arrives|current\s+delivery\s+arrives)"
_TIME = r"\s+(?:over\s+(?:this|the)\s+(?:whole\s+)?period|since\s+the\s+(?:first\s+(?:day|date|row)|start))"
_MORE = r"(?:(?:ask\s+for|request|order|get)\s+(?:more|extra)\s+supplies|use\s+less|(?:start|begin)\s+rationing|cut\s+daily\s+use)(?:\s+(?:now|today|from\s+today|from\s+now\s+on))?"
# (what the sentence says, does yes mean it is so, the whole sentence). Only a sentence that is one of these from start to end is read.
SAYS = {
    'supply_chain': (('switch', True, _WE + _BACKUP), ('switch', False, _WE + _NOT + _BACKUP), ('switch', False, _WE + _OURS), ('switch', True, _WE + _NOT + _OURS),
                     ('current', True, rf"{_STOCK}\s+will\s+last\s+until\s+{_CURRENT}|the\s+current\s+supplier\s+will\s+deliver\s+before\s+the\s+stock\s+runs\s+out|we\s+can\s+wait\s+for\s+the\s+current\s+supplier\s+without\s+running\s+out(?:\s+of\s+stock)?|{_STOCK}\s+covers\s+the\s+wait\s+for\s+the\s+current\s+supplier"),
                     ('current', False, rf"{_STOCK}\s+will\s+not\s+last\s+until\s+{_CURRENT}|{_STOCK}\s+will\s+run\s+out\s+before\s+{_CURRENT}|we\s+will\s+run\s+out\s+of\s+stock\s+if\s+we\s+wait\s+for\s+the\s+current\s+supplier|{_STOCK}\s+does\s+not\s+cover\s+the\s+wait\s+for\s+the\s+current\s+supplier"),
                     ('backup', True, r"the\s+backup\s+supplier\s+(?:can|will)\s+deliver\s+before\s+the\s+stock\s+runs\s+out"), ('backup', False, r"the\s+backup\s+supplier\s+(?:cannot|can't|will\s+not)\s+deliver\s+before\s+the\s+stock\s+runs\s+out")),
    'defense': (('cover', True, rf"{_SUPPLIES}\s+(?:will\s+last\s+until\s+the\s+disruption\s+ends|(?:will\s+)?cover\s+the\s+whole\s+disruption)|we\s+will\s+still\s+have\s+supplies\s+when\s+the\s+disruption\s+(?:is\s+over|ends)"),
                ('cover', False, rf"{_SUPPLIES}\s+(?:will\s+not\s+last\s+until\s+the\s+disruption\s+ends|will\s+run\s+out\s+before\s+the\s+disruption\s+ends|do\s+not\s+cover\s+the\s+whole\s+disruption)|we\s+will\s+have\s+no\s+supplies\s+left\s+when\s+the\s+disruption\s+(?:is\s+over|ends)"),
                ('more', True, _WE + _MORE), ('more', False, _WE + _NOT + _MORE)),
    'finance': (('rise', True, rf"{_PRICE}\s+(?:rose|went\s+up|has\s+(?:gone\s+up|risen)){_TIME}|{_PRICE}\s+is\s+higher\s+at\s+the\s+end\s+than\s+at\s+the\s+start"),
                ('rise', False, rf"{_PRICE}\s+(?:fell|went\s+down|has\s+(?:gone\s+down|fallen)){_TIME}|{_PRICE}\s+is\s+lower\s+at\s+the\s+end\s+than\s+at\s+the\s+start"),
                ('last', True, rf"{_PRICE}\s+went\s+up\s+in\s+the\s+last\s+step|the\s+most\s+recent\s+price\s+change\s+was\s+a\s+rise"), ('last', False, rf"{_PRICE}\s+went\s+down\s+in\s+the\s+last\s+step|the\s+most\s+recent\s+price\s+change\s+was\s+a\s+fall"),
                ('high', True, r"the\s+last\s+price\s+is\s+the\s+highest(?:\s+price)?"), ('high', False, r"the\s+last\s+price\s+is\s+not\s+the\s+highest(?:\s+price)?"),
                ('low', True, r"the\s+last\s+price\s+is\s+the\s+lowest(?:\s+price)?"), ('low', False, r"the\s+last\s+price\s+is\s+not\s+the\s+lowest(?:\s+price)?"))}


def _plain(statement):
    return ' '.join(statement.casefold().replace('’', "'").split()).rstrip('.! ')


def _above(number):
    return None if not number else number > 0


def _so(half, key):
    """Do the calculated facts say so? True, False, or None when they do not settle it."""
    if key in ('current', 'backup', 'cover'):
        found = _cover(half, key)
        return _above(found[2]) if found else None
    if key == 'more':
        found = _cover(half, 'cover')
        return _above(-found[2]) if found else None
    if key == 'switch':
        ours, backup = _cover(half, 'current'), _cover(half, 'backup')
        if not ours or not ours[2]:
            return None
        return False if ours[2] > 0 else _above(backup[2] - ours[2]) if backup else None
    if key in ('rise', 'last'):
        rows = _fact(half, 'high') if key == 'last' and 'last_change' not in (half['fields'].get('removed') or ()) else None
        only = rows and not _fact(half, 'last_change') and rows['formula'] == 'largest of 2 rows'         # then the one change is the latest. ``data`` can hold fewer rows than were counted
        found = _change(half, 'last_change' if key == 'last' and not only else 'change')
        return _above(found[1] - found[0]) if found else None
    change, edge = _change(half, 'change'), _fact(half, key)
    return change[1] == Decimal(re.search(r': (-?[\d.]+) ', edge['text'])[1]) if change and edge else None


COUNTED = {'supply_chain': ('stock', 'sales', 'lead', 'delay', 'backup'), 'defense': ('supply', 'disruption')}        # the figures that the facts use


def _only_time_counts(half):
    """No figure is in use that the facts about stock and supplies leave out, except an extra cost like those in the labelled scenarios."""
    for metric, value in zip(half['data']['metrics'], half['data']['rows'][-1]['values']):
        name = metric['name'].casefold()
        if name == 'backup_extra_cost':
            if metric['unit'].casefold() not in ('percent', '%') or not 0 <= Decimal(value) <= USUAL_COST:
                return False
        elif not any(name in NAMES[role] for role in COUNTED[half['pack']['id']]):
            return False
    return True


def _settled(half):
    """(which facts, 'support' or 'oppose') when the calculated facts plainly settle the decision that was voted on, otherwise None."""
    said = _plain(half['fields']['statement'])
    for key, yes, words in SAYS.get(half['pack']['id'], ()):
        if re.fullmatch(words, said):
            if key in ('switch', 'more') and (half['fields'].get('brief') or not _only_time_counts(half)):
                return None                                    # a note, the price or another figure can change what is sensible
            so = _so(half, key)
            return None if so is None else (key, 'support' if so == yes else 'oppose')
    return None


def facts_side(half):
    """'support', 'oppose', or None when the calculated facts do not settle the decision."""
    return (_settled(half) or ('', None))[1]


def _wrong(half, said):
    """What the facts say, when the votes say the opposite; otherwise nothing."""
    settled = said in ('yes', 'no') and _settled(half)
    if not settled or settled[1] != {'yes': 'oppose', 'no': 'support'}[said]:
        return ''
    key = settled[0]
    if key == 'switch':
        ours, backup = _cover(half, 'current'), _cover(half, 'backup')
        return 'you have enough stock without switching' if ours[2] > 0 else 'you run out with your current supplier, but not with the backup supplier' if backup[2] > 0 \
            else 'with the backup supplier you run out only on the day it arrives' if not backup[2] \
            else f'with the backup supplier you run out for {"a shorter time" if backup[2] > ours[2] else "even longer"}'
    so = _so(half, key)
    if key == 'rise':
        return f'the {_price(half)} went {"up" if so else "down"}'
    return {'current': ('your stock does not last until the delivery arrives', 'your stock lasts until the delivery arrives'), 'backup': ('the backup supplier does not deliver in time', 'the backup supplier delivers in time'),
            'cover': ('your supplies do not last until the end', 'your supplies last until the end'), 'more': ('your supplies last until the end', 'your supplies do not last until the end'),
            'last': ('the latest price change was down', 'the latest price change was up'), 'high': ('the last price is not the highest', 'the last price is the highest'),
            'low': ('the last price is not the lowest', 'the last price is the lowest')}[key][so]


# ---- the votes

AGREE = {'yes': 'agree with', 'no': 'disagree with'}
# (the whole decision, how yes is said, how no is said, both again but short)
ACTIONS = tuple((re.compile(words), *said) for words, *said in (
    (r'switch to the backup supplier(?: now)?', 'switch to the backup supplier', "don't switch to the backup supplier", 'switch', "don't switch"),
    (r"(?:do not|don't) switch to the backup supplier(?: now)?", "don't switch to the backup supplier", 'switch to the backup supplier', "don't switch", 'switch'),
    (r'stay with the current supplier(?: for now)?', 'stay with your current supplier', "don't stay with your current supplier", 'stay', "don't stay"),
    (r'order from both suppliers(?: now)?', 'order from both suppliers', "don't order from both suppliers", 'order from both', "don't order from both"),
    (r'buy(?: now)?', 'buy', "don't buy", 'buy', "don't buy"), (r'sell(?: now)?', 'sell', "don't sell", 'sell', "don't sell"),
    (r'wait and do nothing(?: for now)?', 'wait', "don't wait", 'wait', "don't wait"),
    (r'(?:the|our) supplies will last until the disruption ends', 'your supplies will last until the disruption ends', 'your supplies will not last until the disruption ends', 'they will', "they won't"),
    (r'ask for more supplies(?: now)?', 'ask for more supplies', "don't ask for more supplies", 'ask for more', "don't ask for more")))


def _side_of(votes, total, result=None):
    """'yes', 'no', 'unsure', 'split', 'part', 'few' or 'none', from the plain counts."""
    counts = {'yes': votes['support'], 'no': votes['oppose'], 'unsure': votes['uncertain']}
    usable = sum(counts.values())
    if not usable:
        return 'none'
    top = max(counts, key=counts.get)
    if 2 * usable < total:
        return 'few'
    if usable < total and Decimal(counts[top]) >= CLEAR * usable and 2 * counts[top] <= total:
        return 'part'                                          # "most" is more than half of all of them, so only the counts are told
    if Decimal(counts[top]) < CLEAR * usable or result is not None and result != {'yes': 'support', 'no': 'oppose', 'unsure': 'uncertain'}[top]:
        return 'split'
    return top


def _few(votes, total, what='gave a usable answer, so their votes'):
    usable = sum(votes.values())
    return f'Only {usable} of {total} {WHO} {what} say little.' if usable else f'None of the {total} {WHO} gave a usable answer.'


def _decision(statement):
    return quoted(statement) if len(statement) <= LONG else 'your decision'


def _end(what):
    """A full stop, unless the quoted words bring their own."""
    return '' if re.search(r'[.!?]”\Z', what) else '.'


def _action(statement):
    return next((said for words, *said in ACTIONS if words.fullmatch(_plain(statement))), None)


def _counted(names):
    """ "145 say yes, 100 say no and 11 are not sure", without the ones nobody chose."""
    said = [f'{count} {words}' for count, words, always in names if count or always]
    return ', '.join(said[:-1]) + ' and ' + said[-1]


def _tally(votes, statement):
    words = ('say yes', 'say no') if _action(statement) else ('agree', 'disagree')
    return _counted(((votes['support'], words[0], True), (votes['oppose'], words[1], True), (votes['uncertain'], 'are not sure', False)))


def _voted(doc, side_):
    votes, total, statement = doc['votes'], doc['personas'], doc['fields']['statement']
    what = _decision(statement)
    if side_ in ('none', 'few'):
        return _few(votes, total)
    if side_ == 'part':
        return f'{sum(votes.values())} of {total} {WHO} gave a usable answer on {what}{_end(what)} {_tally(votes, statement)}.'
    if side_ == 'split':
        return f'The advisers are split on {what}{_end(what)} {_tally(votes, statement)}. The advisers are AI personas.'
    count = votes[{'yes': 'support', 'no': 'oppose', 'unsure': 'uncertain'}[side_]]
    who, share = (f'All {total} {WHO}', '') if count == total else (f'Most {WHO}', f' That is {count} of {total}.')
    if side_ == 'unsure':
        return f'{who} are not sure.{share}'
    if action := _action(statement):
        return f'{who} say: {action[side_ == "no"]}{" now" if re.search(r"now$", _plain(statement)) else ""}.{share}'
    return f'{who} {AGREE[side_]} {what}{_end(what)}{share}'


def _what_if(doc):
    if doc['compare'] is None:
        return ['You cancelled this run before it finished.' if doc['stopped'] else 'This run only half finished.' if doc['finished'] else 'This run did not finish.', NO_ANSWER]
    now, then, change = doc['now'], doc['then'], _changes(doc)
    halves = [(half, _side_of(half['votes'], half['personas'], half['result'])) for half in (now, then)]
    facts = _two_facts(now, then, change)
    event = change['event'][0] if any(line.startswith(change['after']) for line in facts) else change['said']          # "that" needs a line that says what
    if few := next((half for half, said in halves if said in ('none', 'few')), None):
        return [*facts, _few(few['votes'], few['personas']), _two_limits(now, then)]
    if any(said == 'part' for _, said in halves):
        tally, what = [_tally(half['votes'], half['fields']['statement']) for half in (now, then)], _decision(doc['fields']['statement'])
        return [*facts, f'Not all {now["personas"]} {WHO} gave a usable answer on {what}{_end(what)} For now, {tally[0]}. If {event}, {tally[1]}.', _two_limits(now, then)]
    wrong = [_wrong(half, said) for half, said in halves]
    both = wrong[0] if wrong[0] == wrong[1] else f'now, {wrong[0]}; if {event}, {wrong[1]}'
    against = f'Both answers go against the facts: {both}. {TRUST}' if all(wrong) else f'But for now, that goes against the facts: {wrong[0]}. {TRUST}' if wrong[0] else \
        f'But {change["event"][1]}, that goes against the facts: {wrong[1]}. {TRUST}' if wrong[1] else ''
    return [*facts, _both_voted(doc['fields']['statement'], *(said for _, said in halves), event), against or _two_limits(now, then)]


def _both_voted(statement, now, then, event):
    action, what = _action(statement), _decision(statement)

    def says(answer):
        return 'are not sure' if answer == 'unsure' else f'say: {action[answer == "no"]}' if action else f'{AGREE[answer]} {what}'
    clear = [answer in ('yes', 'no') for answer in (now, then)]
    if now == then:
        return 'The advisers are split both times. The advisers are AI personas.' if now == 'split' else f'Most {WHO} are not sure, both times.' if now == 'unsure' \
            else f'Most {WHO} say the same both times: {action[now == "no"]}.' if action else f'Most {WHO} {AGREE[now].split()[0]} both times with {what}{_end(what)}'
    if all(clear):
        if action and action[2] == 'they will':                 # what will happen, not what to do
            return f'Most {WHO} say: {action[now == "no"]}, but {action[2 + (then == "no")]} if {event}.'
        return f'Most {WHO} say: {action[now == "no"]} now, but {"do " if then == "yes" and not action[2].startswith("don") else ""}{action[2 + (then == "no")]} if {event}.' if action \
            else f'Most {WHO} {AGREE[now]} {what} now, but {AGREE[then].split()[0]} if {event}.'
    first = 'The advisers are split for now.' if now == 'split' else f'For now, most {WHO} {says(now)}.'
    who = f'most {WHO}' if now == 'split' else 'most'
    return f'{first} If {event}, {"the advisers are split" if then == "split" else f"{who} {says(then)}"}.'.replace('.”.', '.”')


# ---- a suggested plan. Its sentences are a model's words and are never repeated here.

def _reviews(doc):
    votes, total = {'support': doc['votes']['agree'], 'oppose': doc['votes']['disagree'], 'uncertain': doc['votes']['unsure']}, doc['reviewers']
    said = _side_of(votes, total)
    if said in ('none', 'few') or not doc['enough']:
        return _few(votes, total, 'gave a clear answer, so their reviews')
    counts = _counted(((votes['support'], 'agree', True), (votes['oppose'], 'disagree', True), (votes['uncertain'], 'are not sure', False)))
    if said == 'part':
        return f'{sum(votes.values())} of {total} {WHO} gave a clear answer on the suggested plan below: {counts}.'
    if said == 'split':
        return f'The advisers are split on the suggested plan below: {counts}. The advisers are AI personas.'
    count = votes[{'yes': 'support', 'no': 'oppose', 'unsure': 'uncertain'}[said]]
    words = {'yes': 'agree with the suggested plan below', 'no': 'disagree with the suggested plan below', 'unsure': 'are not sure about the suggested plan below'}[said]
    return f'All {total} {WHO} {words}.' if count == total else f'Most {WHO} {words}. That is {count} of {total}.'


def _warned(doc):
    check = doc.get('check')
    if not check:
        return 'The numbers in this plan were not checked.'
    kinds = {note['kind'] for text in (check['summary'], *check['actions'], *check['risks']) for piece in text for note in piece['notes']}
    return 'Some numbers in this plan may be wrong. See the warnings below.' if kinds & {'wrong', 'unknown'} else 'Some numbers in this plan could not be checked. See the notes below.' if kinds else ''


# ---- what was not used

def _not_used(body):
    """{'note', 'items'}: the note only when each number that was typed was used, and every other item by name."""
    items = [item['item'] for item in body['left_out']]
    if plain_words.SENTENCES not in items:
        return {'note': '', 'items': items}
    plan, others = bool(body.get('plan')), [item for item in items if item != plain_words.SENTENCES]

    def no_number(item):
        passage = re.fullmatch(r'Passage \d+: "(.*)"', item, re.S)
        return item.startswith(('Suggested metric ', 'Calculated fact: ')) or plan and item.startswith('The decision “') or passage and len(passage[1]) < 120 and not NUMBER_WORDS.search(passage[1]) and not re.search(r'\d', passage[1])
    known = next(item['reason'] for item in body['left_out'] if item['item'] == plain_words.SENTENCES) == ONLY_FIGURES         # its words were searched for numbers
    if not known or not all(no_number(item) for item in others):
        return {'note': '', 'items': [plain_words.unused(item) for item in items]}
    used = ['numbers'] + ['decision'] * (not plan) + ['question'] * bool(plan or body['fields']['question'])
    return {'note': f'Your {", ".join(used[:-1])} and {used[-1]} were used. The rest of your text was not.', 'items': others}
