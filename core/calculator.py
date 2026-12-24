"""The arithmetic for the search-bar packs, done in code so personas do not have to do it.

A short, fixed list of formulas per pack. One runs only when every metric it needs is present under a known name, in a
matching unit; otherwise it is skipped and the reason is given. Nothing is guessed or converted. Each result is a plain
fact with its formula and assumption, never advice.
"""
from decimal import Decimal, ROUND_HALF_UP
import re

HEADING = 'Calculated facts (already correct, do not recalculate):'
MIXED = 'it names different things in different rows, so nothing is calculated'
DAYS = ('day', 'days', 'days of sales', 'days of stock', 'days of supply')
PER_DAY = re.compile(r'([a-z]+?)s?\s*(?:/|per\s+|a\s+)\s*day')
NAMES = {
    'stock': ('stock_on_hand', 'stock_days', 'days_of_stock'),
    'sales': ('daily_sales', 'daily_demand'),
    'lead': ('normal_lead_time', 'normal_delivery_time'),
    'delay': ('current_delay', 'supplier_delay', 'delay_days'),
    'backup': ('backup_lead_time', 'backup_delivery_time'),
    'price': ('price', 'close', 'closing_price', 'share_price', 'stock_price'),
    'supply': ('days_of_supply', 'supply_days'),
    'disruption': ('disruption_days', 'disruption_length', 'disruption_duration'),
}


def show(number):
    text = f'{number:f}'
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return '0' if text in ('-0', '') else text


def count(number, unit):
    return f'{show(number)} {unit}{"" if abs(number) == 1 else "s"}'


def _fact(key, text, formula, assumption=''):
    return {'id': key, 'text': text, 'formula': formula, 'assumption': assumption}


NEEDS = {'supply_chain': 'It works from figures named stock_on_hand, normal_lead_time, current_delay or backup_lead_time.',
         'finance': 'It works from a figure named price, with at least two rows.',
         'defense': 'It works from figures named days_of_supply and disruption_days.'}


def why_none(pack_id, skipped, removed):
    if removed:
        return 'You removed every calculated fact before the run.'
    if skipped:
        return 'Nothing was calculated. ' + ' '.join(f'{item["item"]}: {item["reason"]}.' for item in skipped)
    return 'Nothing was calculated. ' + NEEDS.get(pack_id, 'This pack has no calculations.')


def headline(fact):
    """(big number, short label) for the result card, read from a fact's own words so saved runs get them too."""
    key, answer = fact['id'], fact['formula'].rsplit('= ', 1)[-1]
    who = 'backup supplier' if key.startswith('backup') else 'current supplier'
    number = answer.lstrip('-')
    days = 'day' if number == '1' else 'days'
    if key == 'wait':
        return answer, f'{days} until the current delivery'
    if key in ('current', 'backup'):
        return number, f'{days} {"without stock" if answer.startswith("-") else "of stock spare"}, {who}'
    if key.endswith('_units'):
        unit = re.search(r'days? short × \S+ (\S+?)s a day', fact['formula'])
        return answer, f'{unit[1] if unit else "unit"}s of demand missed, {who}'
    if key == 'cover':
        return number, f'{days} {"without supply" if answer.startswith("-") else "of supply to spare"}'
    label, _, rest = fact['text'].removesuffix('.').rpartition(': ')
    number, _, unit = rest.partition(' ')
    return number, f'{label} · {unit}'


class _Fields:
    """Looks up one metric by role in the newest row, saying why it cannot be used."""

    def __init__(self, metrics, rows):
        self.metrics, self.rows = metrics, rows

    def find(self, role):
        hits = [at for at, metric in enumerate(self.metrics) if metric['name'].casefold() in NAMES[role]]
        return hits[0] if len(hits) == 1 else None

    def days(self, role):
        at = self.find(role)
        if at is None:
            return None, f'needs one metric named {" or ".join(NAMES[role])}'
        metric = self.metrics[at]
        if metric['unit'].casefold() not in DAYS:
            return None, f'"{metric["name"]}" must be in days, not "{metric["unit"]}"'
        value = Decimal(self.rows[-1]['values'][at])
        if value < 0 and role != 'delay':
            return None, f'"{metric["name"]}" is negative'
        return value, ''


def _cover(key, who, stock, wait, sales, unit, wait_formula, assumption):
    """Days of stock against a wait: spare or short, and the units short when daily sales are known."""
    left = stock - wait
    formula = f'{show(stock)} days of stock − {wait_formula} = {show(left)}'
    if left > 0:
        return [_fact(key, f'{who}: delivery arrives with {count(left, "day")} of stock left.', formula, assumption)]
    if left == 0:
        return [_fact(key, f'{who}: stock runs out on the day the delivery arrives.', formula, assumption)]
    facts = [_fact(key, f'{who}: stock runs out {count(-left, "day")} before the delivery arrives.', formula, assumption)]
    if sales is not None:
        missed = -left * sales
        facts.append(_fact(key + '_units', f'{who}: {count(missed, unit)} of demand cannot be met.',
                           f'{show(-left)} days short × {show(sales)} {unit}s a day = {show(missed)}', 'sales stay the same'))
    return facts


def _supply_chain(fields, skipped):
    if all(fields.find(role) is None for role in ('stock', 'lead', 'delay', 'backup')):
        return []
    facts, sales, unit = [], None, ''
    at = fields.find('sales')
    if at is not None:
        match = PER_DAY.fullmatch(fields.metrics[at]['unit'].casefold())
        value = Decimal(fields.rows[-1]['values'][at])
        if match and value >= 0:
            sales, unit = value, match.group(1)
        else:
            skipped.append({'item': 'Units short', 'reason': f'"{fields.metrics[at]["name"]}" must be a positive number per day, for example units/day'})
    stock, stock_why = fields.days('stock')
    lead, lead_why = fields.days('lead')
    delay, delay_why = fields.days('delay')
    backup, backup_why = fields.days('backup')
    wait = lead + delay if lead is not None and delay is not None else None
    if wait is not None and wait < 0:
        wait, delay_why = None, 'the delay is larger than the lead time'
    if wait is None:
        skipped.append({'item': 'Current supplier wait', 'reason': lead_why or delay_why})
    else:
        facts.append(_fact('wait', f'Current supplier: delivery takes {count(wait, "day")}.',
                           f'normal lead time {show(lead)} + delay {show(delay)} = {show(wait)}',
                           'order placed today, delay does not grow'))
    if wait is not None and stock is not None:
        facts += _cover('current', 'Current supplier', stock, wait, sales, unit, f'{show(wait)} days to wait', 'order placed today, sales stay the same')
    elif wait is not None:
        skipped.append({'item': 'Current supplier stock check', 'reason': stock_why})
    if fields.find('backup') is not None:
        if stock is None or backup is None:
            skipped.append({'item': 'Backup supplier stock check', 'reason': stock_why or backup_why})
        else:
            facts += _cover('backup', 'Backup supplier', stock, backup, sales, unit, f'{show(backup)} days to wait',
                            'ordered today, sales stay the same')
    return facts


def _finance(fields, skipped):
    at = fields.find('price')
    if at is None:
        return []
    metric, rows = fields.metrics[at], fields.rows
    if len(rows) < 2:
        skipped.append({'item': 'Price changes', 'reason': 'needs at least two rows'})
        return []
    name, unit = metric['name'], metric['unit']
    values = [Decimal(row['values'][at]) for row in rows]
    facts = []
    spans = [('change', 'first to last row', 0)] + [('last_change', 'previous to last row', -2)] * (len(rows) > 2)
    for key, label, start in spans:
        first, last = values[start], values[-1]
        difference = last - first
        text = f'{name} change, {label}: {show(difference)} {unit}'
        formula = f'{show(last)} − {show(first)} = {show(difference)}'
        if first > 0:
            percent = (difference / first * 100).quantize(Decimal('0.1'), ROUND_HALF_UP)
            percent = percent if percent else Decimal('0.0')
            text += f' ({percent}%)'
            formula += f'; {show(difference)} ÷ {show(first)} × 100'
        facts.append(_fact(key, text + '.', formula, '' if first > 0 else 'no percentage from a zero or negative start'))
    facts.append(_fact('high', f'Highest {name}: {show(max(values))} {unit}.', f'largest of {len(values)} rows'))
    facts.append(_fact('low', f'Lowest {name}: {show(min(values))} {unit}.', f'smallest of {len(values)} rows'))
    return facts


def _defense(fields, skipped):
    if fields.find('supply') is None and fields.find('disruption') is None:
        return []
    supply, supply_why = fields.days('supply')
    disruption, disruption_why = fields.days('disruption')
    if supply is None or disruption is None:
        skipped.append({'item': 'Supply against disruption', 'reason': supply_why or disruption_why})
        return []
    left = supply - disruption
    text = (f'Supply lasts {count(left, "day")} beyond the disruption.' if left > 0 else
            'Supply runs out on the day the disruption ends.' if left == 0 else
            f'Supply runs out {count(-left, "day")} before the disruption ends.')
    return [_fact('cover', text, f'{show(supply)} days of supply − {show(disruption)} days of disruption = {show(left)}',
                  'the disruption starts today and use stays the same')]


FORMULAS = {'supply_chain': _supply_chain, 'finance': _finance, 'defense': _defense}


def calculate(pack_id, metrics, rows, mixed=False):
    """(facts, skipped). ``rows`` are the usable rows, oldest first, with values already checked to be plain numbers."""
    skipped = []
    if pack_id not in FORMULAS or not rows:
        return [], skipped
    moments = [row.get('moment') for row in rows]
    why = ('the rows are about different things' if mixed else
           'two rows have the same time' if len(rows) > 1 and len(set(moments)) != len(moments) else '')
    names = [metric['name'].casefold() for metric in metrics]
    if not why and any(sum(name in aliases for name in names) > 1 for aliases in NAMES.values()):
        why = 'more than one value could mean the same thing (several products?)'
    if why:
        return [], [{'item': 'Calculations', 'reason': why}]
    try:
        facts = FORMULAS[pack_id](_Fields(metrics, rows), skipped)
        if len(rows) > 1 and pack_id != 'finance':
            for fact in facts:
                fact['assumption'] = ', '.join(filter(None, (fact['assumption'], 'newest row')))
        return facts, skipped
    except ArithmeticError:
        return [], [{'item': 'Calculations', 'reason': 'the numbers are too large or too small to work out'}]
