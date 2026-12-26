"""Which of the three the typed words ask for: a vote (the default), a What if, or a suggested plan.

Plain code, no model. Only words the user typed come here: never a file, a long paste, a typed table, or words in quotes.
``choose`` gives one answer only when the words plainly say it; words that fit more than one, or that only hint at one, are asked
about on the card. ``take`` separates the request from the data, so "What if the supplier is 10 days late?" is never read
as a delay that exists today. Nothing here starts a run.
"""
import re

from core import translator
from core.seed_files import DECISION, LABELLED, SUGGESTED

MODES = ('vote', 'what_if', 'plan')
MINUTES = {'vote': 40, 'what_if': 90, 'plan': 35}          # measured on this Mac, rounded up (docs/search-bar-tools.md)
NAMES = {'vote': 'Vote', 'what_if': 'What if', 'plan': 'Suggest a plan'}
DOES = {'vote': 'the personas support or oppose one decision',
        'what_if': 'the personas vote twice, on today and on your change',
        'plan': 'one persona writes a plan and the others review it'}

TABLE_ROW = re.compile(r'[^\n|]*\|[^\n]*\|[^\n]*|\s*\|?[\s:|-]*-{3}[\s:|-]*')
QUOTED = re.compile(r'“[^”\n]*”|"[^"\n]*"')
# The same places where core.translator cuts sentences. "Max. 5" is one sentence.
_EDGE = re.compile(r'(?<!\bmax\.)(?<!\bmin\.)(?<!\bapprox\.)(?<!\best\.)(?<!\bca\.)(?<=[.!?])\s+|\n+', re.I)
_NOT = re.compile(r"(?:\b(?:no|not|never|without|don't|do\s+not|instead\s+of|rather\s+than)\b)(?:\s+(?:a|an|any|the|me|us|need|want|do|run|make|give|suggest|just|some|of|for|really)){0,5}\s*$", re.I)
_FILLER = re.compile(r"(?:(?:and|but|so|or|now|also|then|ok(?:ay)?|well|please|hi|hey|hello|thanks|maximus|actually|sorry)\b[\s,.!:;–—-]*)+", re.I)

# ---- What if
_ASK_IF = r"(?:when|if)"
WHAT_IF = re.compile(
    rf"\bwhat[\s-]*if(?:'s)?\b(?P<noun>(?:\s+(?:analysis|scenario|test|run|comparison|vote|question|check|case))?)"
    rf"|\b(?:what|how)\s+(?:happens|would\s+happen|will\s+happen|could\s+happen|changes|would\s+change|will\s+change|about)\b(?:\s+(?!{_ASK_IF}\b)[^\s,;?]+){{0,6}}?\s+{_ASK_IF}\b"
    rf"|\b(?:how|what)\s+(?:would|will|do|does|could)\s+(?:the\s+|our\s+|my\s+|your\s+|their\s+)?(?:votes?|result|results|answer|answers|personas?|outcome|decision|facts?|numbers?|this|that|it|things?)\s+(?:look|change|vary|differ|move|be|shift|vote|say|decide)\b(?:\s+(?!{_ASK_IF}\b)[^\s,;?]+){{0,4}}?\s+{_ASK_IF}\b"
    rf"|\b(?:would|will|does|do|could)\s+(?:the\s+|our\s+|my\s+|your\s+|their\s+)?(?:votes?|result|results|answer|answers|personas?|outcome|decision|facts?|numbers?|this|that|it|anything|things?)\s+(?:still\s+)?(?:change|be|differ|look|vote|hold|stay|say|decide|move)\b(?:\s+(?!{_ASK_IF}\b)[^\s,;?]+){{0,4}}?\s+{_ASK_IF}\b"
    rf"|\b(?:would|will|do|does|should)\s+(?:they|you|we|i|the\s+personas)\s+still\b(?:\s+(?!{_ASK_IF}\b)[^\s,;?]+){{1,8}}?\s+{_ASK_IF}\b", re.I)
# These may also describe the situation itself ("Suppose we have 21 days of stock"), so they are asked about.
SUPPOSE = re.compile(r"(?:let's\s+|let\s+us\s+|just\s+|can\s+you\s+|could\s+you\s+|we\s+|i\s+)?(?:suppos(?:e|ing)|imagin(?:e|ing)|assum(?:e|ing)|pretend|picture|say|in\s+case)\b(?:\s+that\b)?\s*,?", re.I)
IF = re.compile(r"(?<!\bas\s)(?<!\bonly\s)\b(?:even\s+)?if\b(?!\s+(?:possible|you\s+can|needed|necessary|so|not|any|relevant|useful)\b)", re.I)
SCENARIO = re.compile(r".*\b(?:scenario(?:\s+(?:\d+|[a-z])(?=\s*[:,.–—-]))?|hypothetical(?:ly)?)\b(?:\s+(?:in\s+which|that|with|where|of))?", re.I)
TRIED = re.compile(r"(?:compare|contrast|simulate|try|test)\b(?:\s+(?:it|this|that|them))?(?:\s+(?:with|against))?", re.I)
MORE = re.compile(r"(?:or|and|maybe|perhaps)\b[\s,]*(?:(?:(?:what\s+)?if|with|by|even|only)\s+)*[$€£¥₹]?\d[\d.,]*\s?%?(?:\s*[^\W\d]+){0,3}\s*[?.!]*"
                  r"|(?:or|and|maybe|perhaps)\b(?!.*\b(?:we|i|our|my|have|has|now|today|currently|normally|usually)\b)(?=.*\d).*\?", re.I)              # "What if it is 10 days late? Or 15 days?"
# A sentence behind a What if that goes on with it: "Then sales fall to 100.", "We would have 5 days of stock." Other words about today keep it with the data.
GOES_ON = re.compile(r"(?=.*\d)(?:(?=.*(?:\b(?:would|will|then(?!\s+again\b)|in\s+(?:this|that|such\s+a)\s+case|after\s+that|that\s+(?:means|leaves))\b|['\u2019](?:d|ll)\b)).*|(?!.*\b(?:we|i|our|my|have|has|now|today|currently|normal|normally|usual|usually|current)\b)(?:and|then(?!\s+again\b)|also|plus|or|in\s+that\s+case|at\s+the\s+same\s+time|meanwhile)\b.*"
                     r"|(?!.*\b(?:now|today|currently|normally|usually)\b)(?!(?:we|i)\s+(?:still\s+|only\s+)?have\s+\D{0,12}\d[\d.,]*\D*\Z).*\b(?:rise|fall|drop|grow|increase|decrease|jump|climb|shrink|go(?:es)?\s+(?:up|down)|double)s?\b.*)", re.I | re.S)
ABOUT_TODAY = re.compile(r"\b(?:we|i|our|my|have|has|now|today|currently|normal|normally|usual|usually|current)\b", re.I)
COMPARE = re.compile(r"(?:compare|contrast|simulate|try|test)\b(?=.*\d)|.*\b(?:scenario|hypothetical(?:ly)?)\b", re.I)
WITH = re.compile(r'\b(?:would|will|could)\b.*\b(?:with|at)\b.*\d', re.I)
# "What if we switch to the backup now?" is a decision, not a changed figure.
WE_DO = re.compile(r"(?:we|i|they|you)\s+(?:just\s+|simply\s+|now\s+|had\s+)?(?:do\s+nothing|(?:switch|buy|sell|hold|keep|stay|order|move|wait|stop|start|cancel|approve|reject|evacuate|deploy|withdraw|replace|hire|invest|postpone|expand|ration)(?:ed|ped|led)?|bought|sold|held|kept|withdrew)\b", re.I)

# ---- Suggest a plan
_WHO = r'(?:i|we|you|they|one|the\s+(?:team|company|business))'
_THING = (r"(?:(?:action\s+|recovery\s+|response\s+|rescue\s+|step[\s-]by[\s-]step\s+)?plan(?!\s+b\b)s?|proposals?|strateg(?:y|ies)|course\s+of\s+action|next\s+(?:steps?|moves?|actions?)|way\s+(?:out|forward|ahead)|solutions?|fix(?:es)?|response"
          r"|advice|suggestions?|recommendations?|ideas?|options|actions?|steps?|something|what\s+to\s+do|how\s+to)")
_ACT = (r'(?:do|respond|react|handle|deal|fix|solve|proceed|prepare|avoid|prevent|cope|act|manage|cover|bridge|get\s+(?:out|through|around|by)|plan|reduce|protect|survive|keep|mitigate|recover|improve|tackle|address|approach'
        r'|go\s+(?:about|on|from|forward)|make|save|stop|close|minimi[sz]e|limit|secure|ensure|cut|lower|raise|increase|decrease|stay|meet|reach|balance|stretch|replace|pay|afford|change|switch|fill|find|sell|win|speed)')
PLAN = re.compile(
    rf"\bwhat\s+(?:else\s+|exactly\s+|on\s+earth\s+)?(?:should|can|could|would|must|do|shall|might|ought|to)\s+(?:{_WHO}\s+)?(?:best\s+|now\s+|need\s+to\s+|have\s+to\s+|then\s+|to\s+)?(?:do|try|suggest|recommend|advise|propose)\b"
    rf"|\bhow\s+(?:best\s+)?(?:should|can|could|do|would|must|shall|to)\s+(?:{_WHO}\s+)?(?:best\s+)?{_ACT}\b"
    rf"|\b(?:suggest|recommend|propose|draft|make|give|write|create|show|find|build|need|needs|want|prepare|get|come\s+up\s+with|work\s+out|develop|put\s+together|think\s+of|offer|provide|like|figure\s+out|design|outline)\s+(?:(?:me|us)\s+)?(?:(?:a|an|the|some|any|your|our|my|one|good|better|best|clear|simple|short|quick|possible|few|new|concrete)\s+){{0,4}}{_THING}\b"
    rf"|\b(?:advise|guide)\s+(?:me|us)\b|\bplan\s+(?:for\s+(?:me|us)|our\s+(?:next|response)|a\s+(?:response|way))\b"
    rf"|\b(?:any|got\s+any|have\s+you\s+got\s+any)\s+(?:good\s+|better\s+|other\s+)?(?:ideas?|suggestions?|advice|recommendations?|solutions?|proposals?)\b"
    rf"|\b(?:what(?:'s|\s+is|\s+are|\s+would\s+be|\s+might\s+be)|which\s+is)\s+(?:the|our|my|your|a)\s+(?:\w+\s+){{0,2}}?(?:plan|options|(?:next|best|right|smartest|safest|wisest)\s+(?:steps?|moves?|options?|actions?|thing|approach|response|way)|course\s+of\s+action|way\s+(?:out|forward|ahead)|solution|advice|recommendation|suggestion|response)\b"
    rf"|\bhelp\s+(?:me|us)\s+(?:to\s+)?(?:decide|plan|choose|out|with\s+(?:a|the)\s+plan|respond|solve|fix|find|figure)\b"
    rf"|\bwhat\s+(?:now|next|(?:do|would)\s+you\s+(?:do|suggest|recommend|advise|propose))\s*(?:[?!.]|$)|\bwhere\s+do\s+(?:we|i)\s+go\s+from\s+here\b"
    rf"|\btell\s+(?:me|us)\s+(?:what|how)\s+(?:to|we\s+should|i\s+should)\b", re.I)
PLAN_HINT = re.compile(r"\b(?:plans?|suggest\w*|recommend\w*|advi[sc]e|options?|ideas?|strateg(?:y|ies)|proposals?|solutions?|next\s+steps?|thoughts?|help|do\s+you\s+think|way\s+(?:out|forward))\b", re.I)

# ---- a vote
VOTE = re.compile(r'\b(?:votes?|voting|poll)\b', re.I)
SHOULD = re.compile(r"(?:(?:should|shall|must)\s+(?:we|i|they)\b|is\s+it\s+(?:(?:a\s+)?(?:good|right)\s+time|time|wise|smart|right|better|ok(?:ay)?)\s+to\b)", re.I)
ASKS_US = re.compile(r"(?:can|could|would|will)\s+you\b|please\b|i\s+(?:want|need|would\s+like|'d\s+like)\b|we\s+(?:want|need|would\s+like)\b|(?:plan|help|advise|think|ideas?|advice|suggestions?|recommendations?|options)\b", re.I)
# Where a What if ends and a question or decision about it begins: "..., should we switch?"
_TAIL = re.compile(r"\s*(?:[,;–—]|\s-)\s*(?:then\s+|and\s+|so\s+)?(?=(?:should|shall|do|does|would|will|is|are|can|could|what|how|which)\s)|\s+then\s+(?=(?:should|do|would|will|what)\b)", re.I)
_BREAK = re.compile(r"(?:[,;:–—-]\s*now\b|[\s,;:–—-]|\b(?:and|so|but|then|or)\b)*$", re.I)
_LEAD_IN = re.compile(r"(?:(?:please|can\s+you|could\s+you|i\s+want(?:\s+to)?|i\s+wonder|let's|let\s+us|now)\s+)*(?:(?:run|do|make|try|show|give|want|see|wonder)\s*)?(?:(?:me|us)\s*)?(?:an?|the|another)?[\s,]*", re.I)


# On an open card, "How do I change this?" is a question about the card. Only words that plainly ask for a plan change the run.
_ASKS_PLAN = re.compile(
    rf"(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?|i(?:'d|\s+would)?\s+(?:want|like)\s+(?:you\s+to\s+)?)?(?:"
    rf"what\s+(?:should|can|could|must|do|would)\s+(?:we|i|you)\s+(?:do|try|suggest|recommend|advise|propose)(?:\s+(?:now|next|here|first|about\s+.+|to\s+.+))?"
    rf"|(?:suggest|recommend|propose|draft|give|write|create|make|need|want|show|find)\s+(?:(?:me|us)\s+)?(?:(?:a|an|some|any|one|good|better|clear|simple|short|new)\s+)*{_THING}(?:\s+(?:instead|now|for\s+.+|to\s+.+|by\s+.+|led\s+by\s+.+|please))?"
    rf"|(?:i|we)\s+(?:need|want)\s+(?:a|some)\s+{_THING}|advise\s+(?:me|us)|help\s+(?:me|us)\s+(?:to\s+)?decide|what\s+now|any\s+(?:ideas|suggestions|advice))[\s.!?]*", re.I)
_ON_THE_CARD = re.compile(r"\b(?:this|it|that|undo|save|stop|seed|card|list|buttons?|press|click|tap|close|run|again|mistakes?|typed?|figures?|numbers?|personas?|change|remove|delete|edit|question|plan|lead|vote|stock|delay|sales)\b", re.I)
CONTROLS = re.compile(r"\b(?:undo|save|seed|card|list|buttons?|press|click|tap|close|run|mistakes?|typos?|types?|typed|wrong|figures?|numbers?|personas?|answers?|change|remove|delete|edit|correct|yes)\b", re.I)


def asks_for_a_plan(text, open_plan=False):
    """Words typed on an open card that plainly ask for a plan. With a plan open, another "How do we ...?" is its new question."""
    bare = _bare(_masked(text.strip()))
    if re.search(r'\d', bare) or len(sentences(text)) != 1:
        return False
    return bool(_ASKS_PLAN.fullmatch(bare)) and not CONTROLS.search(bare) or open_plan and bool(re.match(rf"how\s+(?:should|can|could|do|would)\s+(?:we|the\s+(?:team|company|business))\s+{_ACT}\b", bare, re.I)) and not _ON_THE_CARD.search(bare)


def sentences(text):
    """(start, end) of each sentence or line."""
    edges = [(match.start(), match.end()) for match in _EDGE.finditer(text)]
    starts, ends = [0] + [end for _, end in edges], [start for start, _ in edges] + [len(text)]
    return [(start, end) for start, end in zip(starts, ends) if text[start:end].strip()]


def _spoken(text):
    """The sentences outside a table written with "|": its cells are data, never a request. They stay where they are."""
    spans, at = [], 0
    for line in text.split('\n'):
        if TABLE_ROW.fullmatch(line):
            spans.append((at, at + len(line)))
        at += len(line) + 1
    if len(spans) < 2:
        return sentences(text)
    return [(start, end) for start, end in sentences(text) if not any(first <= start < last for first, last in spans)]


def _masked(sentence):
    """The sentence with everything in quotes blanked out: quoted words ask for nothing."""
    return QUOTED.sub(lambda match: '_' * len(match.group()), sentence.replace('\u2019', "'"))


def _said(pattern, sentence):
    """The first match that is not negated ("no plan needed", "not a what if"), or None."""
    return next((match for match in pattern.finditer(sentence) if not (_NOT.search(sentence[:match.start()]) and not re.search(r'\bwhy\s+not\s*$', sentence[:match.start()], re.I))), None)


def _bare(sentence):
    match = _FILLER.match(sentence)
    return sentence[match.end():] if match else sentence


def _asks_if(sentence):
    """The words that only hint at a What if, or None."""
    bare = _bare(sentence)
    offset = len(sentence) - len(bare)
    if match := SUPPOSE.match(bare):
        return offset + match.start(), offset + match.end()
    match = IF.search(bare)
    if match and (bare.rstrip().endswith('?') or match.start() == 0 and re.search(r'\d', bare)):
        return offset + match.start(), offset + match.end()
    return None


def _signals(sentence):
    """(plain signals, hints) of one sentence."""
    said, bare = _masked(sentence), _bare(_masked(sentence))
    if LABELLED.match(bare):                                  # "Vote on: ..." and "Statement: ..." hold a decision, whatever it says
        return {'vote'}, set()
    plain, hints = set(), set()
    what_if, plan, vote = _said(WHAT_IF, said), _said(PLAN, said), _said(VOTE, said)
    decided = bool(DECISION.match(bare)) or sentence.strip() in SUGGESTED
    if what_if:
        plain.add('what_if')
        clause = _clause(said, what_if.end())[0]
        if WE_DO.match(clause) and not re.search(r'\d', clause):
            hints.add('vote')
    if plan and not (what_if and what_if.start() <= plan.start() < what_if.end()):
        plain.add('plan')
    if decided and not (plan and plan.start() <= len(said) - len(bare)) or SHOULD.match(bare) or vote and not what_if:
        plain.add('vote')
    if not plain & {'what_if'} and (_asks_if(said) or COMPARE.match(bare) or bare.rstrip().endswith('?') and WITH.search(bare)):
        hints.add('what_if')
    if not plain and PLAN_HINT.search(bare) and (bare.rstrip().endswith('?') or ASKS_US.match(bare)) and not _NOT.search(bare[:PLAN_HINT.search(bare).start()]):
        hints.add('plan')
    return plain, hints


def choose(words):
    """{'mode': ...} when the words plainly ask for one, else {'mode': '', 'options': [...]}, the ones that fit first."""
    text = translator.unwrapped(words)
    plain, hints = set(), set()
    for start, end in _spoken(text):
        more, unsure = _signals(text[start:end])
        plain |= more
        hints |= unsure
    clear = plain - {'vote'} if 'what_if' in plain and 'plan' not in plain else plain       # a decision beside a What if is what is voted on
    hints -= clear
    if len(clear) <= 1 and not hints:
        return {'mode': next(iter(clear), 'vote'), 'options': []}
    first = [mode for mode in MODES if mode in clear | hints or mode == 'vote' and not clear]
    return {'mode': '', 'options': first + [mode for mode in MODES if mode not in first]}


def _clause(sentence, at):
    """(what is supposed, the question or decision behind it) for a What if whose words begin at ``at``."""
    rest = sentence[at:].strip(' ,:;–—-')
    rest = re.sub(r'^(?:with|where|in\s+which|of|for|that)\s+', '', rest, flags=re.I)
    cut = _TAIL.search(rest)
    if not cut:                                   # "..., switch to the backup supplier?"
        cut = next((match for match in re.finditer(r'\s*[,;–—]\s*(?:then\s+)?', rest) if DECISION.match(rest[match.end():]) and not re.search(r'\d', rest[match.end():])), None)
    return (rest[:cut.start()], rest[cut.end():]) if cut else (rest, '')


def _sentence(text, end='.'):
    text = text.strip(' ,;:–—-')
    return text[:1].upper() + text[1:] + ('' if text[-1:] in '.!?' else end) if text else ''


def take(words, mode):
    """(the words that are left as data, the request itself) for the mode that was chosen.

    ``what_if``: the request is a list, one entry for each supposed change, without "what if". ``plan``: it is the question."""
    text = translator.unwrapped(words)
    if mode == 'vote':
        return words, []
    kept, taken, at, listed, numbered, colon = [], [], 0, None, False, False         # ``listed``: the lines under a bare "What if:" hold the changes
    for start, end in _spoken(text):
        found = (_take_what_if if mode == 'what_if' else _take_question)(text[start:end])
        if found is None and mode == 'what_if':
            line, gap = text[start:end].strip(), text[at:start]
            bulleted = re.match(r'(?:[-*•+]|\d+[.)](?=\s|$))', line)
            if listed and gap.count('\n') < 2 and re.fullmatch(r'\d+[.)]', line):             # "1." of a numbered list
                found = [], []
            elif listed and gap.count('\n') < 2 and (listed == ':' or bulleted or numbered) and re.search(r'\d', line) and not DECISION.match(line):
                found = [], [re.sub(r'^\s*(?:[-*•+]|\d+[.)](?=\s))\s*', '', line).strip(' .;,')]
            elif listed is False and gap.count('\n') < 2 and (MORE.fullmatch(line) or GOES_ON.fullmatch(line) or colon and '\n' not in gap and re.search(r'\d', line) and not DECISION.match(line) and not ABOUT_TODAY.search(line)):
                found = [], [re.sub(r'^(?:(?:or|and|maybe|perhaps|then|also|plus|in\s+that\s+case|at\s+the\s+same\s+time|meanwhile)\b[\s,]*)+(?:(?:what\s+)?if\b)?', '', line, flags=re.I).strip(' .!?,')]
            else:
                listed = None
            numbered = found == ([], [])
        elif found is not None and mode == 'what_if':
            colon = bool(re.search(r'what[\s-]*if\s*:', text[start:end], re.I))
            if text[start:end].rstrip().endswith(':') and found[1] and not re.search(r'\d', ' '.join(found[1])):
                found = found[0], []                           # "What if the following happens:"
                listed, numbered = ':', False
                kept.append(text[at:start] + ' '.join(filter(None, found[0])))
                at = end
                continue
            listed, numbered = False if found[1] else re.search(r'what[\s-]*if\s*([:?]?)$', text[start:end].strip(), re.I) and (text[start:end].strip()[-1:] if text[start:end].strip()[-1:] == ':' else '-') or None, False
        if found is None:
            continue
        left, asked = found
        kept.append(text[at:start] + ' '.join(filter(None, left)))
        taken += asked
        at = end
    kept.append(text[at:])
    return ''.join(kept).strip(), taken


_FIGURE = re.compile(r"[$€£¥₹%]|\b(?:stocks?|inventory|sales|sell|sold|demand|units?|deliver\w*|lead\s*times?|late|delay\w*|backup|costs?|prices?|suppl\w+|reserves?|disruptions?|volumes?|shares?)\b", re.I)


def unused(words, rest, asked):
    """The typed numbers that are neither data nor a part of the request, so that they can be listed as left out."""
    words = re.sub(r'(?m)^\s*\d+[.)](?=\s)|\bscenario\s+\d+', '', translator.unwrapped(words), flags=re.I)          # the numbers of a list
    rest = re.sub(r'(?m)^\s*\d+[.)](?=\s)', '', rest)
    left = re.findall(r'\d+(?:[.,]\d+)*', words)
    for number in re.findall(r'\d+(?:[.,]\d+)*', ' '.join([rest, *asked])):
        if number in left:
            left.remove(number)
    return left


def _figures_before(text):
    """The part of "What happens to our 21 days of stock if" that holds a figure of today, or ''."""
    text = re.sub(r'\bscenario\s+\d+', '', text, flags=re.I)
    if not (digit := re.search(r'[$€£¥₹]?\d', text)) or not _FIGURE.search(text):
        return ''
    words = []
    for word in reversed(text[:digit.start()].split()):
        if re.fullmatch(r"(?:what|how|compare|contrast|simulate|test|try|happens?|would|will|could|do|does|changes?|about|to|with|at|on|they|we|you|i|it|still|switch|vote|votes|say|support|be|for|and|if|when)", word.strip(',:;'), re.I):
            break
        words.insert(0, word)
    return ' '.join([*words, re.sub(r'\s+(?:if|when|with|against|to|and)\s*$', '', text[digit.start():], flags=re.I)])


def _take_what_if(sentence):
    said = _masked(sentence)
    if LABELLED.match(_bare(said)):
        return None
    match = _said(WHAT_IF, said)
    begin, stop = match.span() if match else _asks_if(said) or (None, None)
    if begin is None:
        if not COMPARE.match(_bare(said)):
            return None
        begin = len(said) - len(_bare(said))
        cue = SCENARIO.match(said) or TRIED.match(said, begin)
        beside = re.match(r'(?:compare|contrast|test)\b(?!.*\b(?:with|against)\s*$)', said[begin:cue.end()], re.I) and re.search(r'(?<=\d)([^,;]*?)\b(?:with|against|to)\b(?=[^,;]*\d)', said[cue.end():], re.I)
        stop = cue.end() + beside.end() if beside else cue.end()
        if not re.search(r'\d', said[stop:]):
            return None
    before = _BREAK.sub('', sentence[:begin])
    before = '' if _FILLER.fullmatch(before + ' ') or _LEAD_IN.fullmatch(before) else before
    supposed, tail = _clause(sentence, stop)
    supposed = supposed.strip(' .!?')
    more = []
    if tail and _said(WHAT_IF, _masked(tail)) and (second := _take_what_if(tail)):     # "..., what if sales are 300?"
        tail, more = ' '.join(filter(None, second[0])), second[1]
    today = _figures_before(sentence[begin:stop])
    ends = '?' if SHOULD.match(_bare(before)) or re.match(r'(?:do|does|would|will|can|could|is|are|how|what)\b', _bare(before), re.I) else '.'
    asks = '.' if DECISION.match(tail) else '?'
    return [_sentence(before, ends), _sentence(today), _sentence(tail.rstrip('?') if asks == '.' else tail, asks)], ([supposed] if supposed else []) + more


def _take_question(sentence):
    said = _masked(sentence)
    match = _said(PLAN, said)
    if LABELLED.match(_bare(said)):
        return None
    if not match:
        hinted = PLAN_HINT.search(said) and (said.rstrip().endswith('?') or ASKS_US.match(_bare(said)))
        return ([sentence] if re.search(r'\d', said) else [], [_sentence(_bare(sentence), '?' if said.rstrip().endswith('?') else '.')]) if hinted else None
    before = _BREAK.sub('', sentence[:match.start()])
    if re.search(r'\d', before) or DECISION.match(_bare(before)):              # "The supplier is 10 days late, what should we do?"
        sentence, left = sentence[match.start():], [_sentence(before)]
    else:
        sentence, left = _bare(sentence), []
    if re.search(r'\d', _masked(sentence)):       # its numbers may be data too, so the reader sees them and asks when unsure
        left.append(sentence)
    return left, [_sentence(sentence, '?' if re.match(r'(?:what|how|which|where|any)\b', sentence, re.I) else '.')]
