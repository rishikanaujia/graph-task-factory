"""Grounding: what a question's words refer to in the graph, found without a model.

A question names things as people say them. Grounding walks the graph from
those words to stored values, to the columns and tables that hold them, and to
the joins between those tables:

1. **Find values.** Runs of the question's words are looked up as stored
   values, longest first: exactly, and then by their words, which also finds a
   value that is abbreviated or cut short in the data.
2. **Rank tables.** A table scores for each of the question's values it holds
   and for words of the question in its name or its columns' names.
3. **Join them.** The trusted joins between the chosen tables, and a table that
   links two of them where none joins them directly.

No model is asked (GRD-1 in the first design; SOL-3 now). Every match says how
it was found, and words that led nowhere are listed, so a reader can see what
grounding did and did not find.

Full-text search alone ranks an abbreviated value below a longer one that
shares more whole words (tried on Relate 1.5: "Electrical Engineering and
Computer Science" finds "Computer Science and Engineering" before "Electrical
Eng & Computer Sci"). So the search only gathers candidates, and they are
ranked here by how much of the question each one accounts for.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from graph_task_factory.engine.graph.store import GraphStore, ValueHome, normalise, usable_join

# Longest run of words looked up as one value.
MAX_PHRASE = 6
# A candidate found by its words is kept only if at least this share of its own
# words is accounted for by the question.
MIN_COVERAGE = 0.6
# A value found by its words takes those words out of the search for single-word
# values only when at least this many different words of the question point at
# it. Two words pointing at a value is weaker: "Mathematics department" finds a
# stored "Department of Mathematics", and "Mathematics" alone must still be looked up.
WORDS_TO_CLAIM = 3
# Homes of one value listed for a solver, most rows first.
HOMES_SHOWN = 6
# Joins listed for a solver, strongest first: a long list buries the ones that matter.
JOINS_SHOWN = 15
# Tables suggested at most.
TABLES_SUGGESTED = 10
# What a word of the question counts for when it is in a table's name, and in one of its columns' names.
# A value the table holds counts 1. Measured on five hand-written questions of the development database
# (17 reference tables): 0.5 and a tie-breaker found 12 in the ten tables suggested, these find 13, and names
# alone find 15 (ROADMAP, E10). Starting values on a small sample, not settled ones.
NAME_WORD = 1.0
COLUMN_WORD = 0.25
# Words that carry no reference to data.
_STOP = frozenset(
    [
        "a",
        "about",
        "all",
        "also",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "between",
        "both",
        "but",
        "by",
        "can",
        "did",
        "do",
        "does",
        "each",
        "every",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "many",
        "more",
        "most",
        "much",
        "no",
        "not",
        "number",
        "of",
        "on",
        "only",
        "or",
        "other",
        "out",
        "over",
        "per",
        "same",
        "so",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "under",
        "up",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "whose",
        "why",
        "will",
        "with",
        "within",
        "without",
        "list",
        "show",
        "give",
        "find",
        "return",
        "provide",
        "name",
        "names",
        "total",
        "count",
        "sum",
        "average",
        "highest",
        "lowest",
        "top",
        "first",
        "last",
        "most",
        "least",
        "please",
    ]
)


@dataclass(frozen=True)
class ValueMatch:
    """A stored value the question refers to, and every column that holds it."""

    phrase: str  # the question's words
    value: str  # the value's text as it is found by (lower case)
    how: str  # "exact" or "words"
    # Share of the value's own words the question accounts for; 1.0 for an exact match.
    coverage: float
    homes: tuple[ValueHome, ...]


@dataclass
class Grounding:
    question: str
    matches: list[ValueMatch] = field(default_factory=list)
    # Tables suggested, best first, each with its score and why.
    tables: list[tuple[str, float, str]] = field(default_factory=list)
    # Trusted joins among the suggested tables, as the store returns them.
    joins: list[dict] = field(default_factory=list)
    # Words of the question that matched no stored value and no table or column name.
    not_found: list[str] = field(default_factory=list)

    @property
    def table_names(self) -> list[str]:
        return [name for name, _, _ in self.tables]


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9]+", text)


def _name_words(name: str) -> set[str]:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)
    return {w.lower() for w in re.split(r"[^A-Za-z0-9]+", spaced) if len(w) >= 3}


def _accounts_for(question_word: str, value_word: str) -> bool:
    """Whether a word of the question stands for a word of a value: the same, or
    one is the start of the other (`engineering` for `eng`, `prog` for `program`)."""
    a, b = question_word.lower(), value_word.lower()
    if a == b:
        return True
    return len(a) >= 3 and len(b) >= 3 and (a.startswith(b) or b.startswith(a))


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _exact(store: GraphStore, question: str, words: list[str], used: set[int], lengths: range) -> list[ValueMatch]:
    """Runs of the question's words that are stored values as they stand, longest first."""
    found = []
    for length in lengths:
        for start in range(0, len(words) - length + 1):
            span = range(start, start + length)
            if any(i in used for i in span):
                continue
            run = words[start : start + length]
            if run[0].lower() in _STOP or run[-1].lower() in _STOP or (length == 1 and len(run[0]) < 2):
                continue
            # The words as written in the question, with whatever stood between them.
            written = re.search(r"[^A-Za-z0-9]+".join(re.escape(w) for w in run), question)
            phrase = written.group(0) if written else " ".join(run)
            homes = store.find_value(normalise(phrase))
            if homes:
                found.append(ValueMatch(phrase, normalise(phrase), "exact", 1.0, tuple(homes)))
                used.update(span)
    return found


def _by_words(store: GraphStore, words: list[str], used: set[int]) -> list[ValueMatch]:
    """Values of two or more words that the question's remaining words account for.

    This is how a value that is abbreviated or cut short in the data is found:
    "Harvard Cross-Enrollment Program" for a stored "Harvard Cross-Enrollment
    Prog". A one-word value is never matched this way, only exactly: a short
    word that happens to start a longer one is not a reference to it.
    """
    left = [i for i, w in enumerate(words) if i not in used and w.lower() not in _STOP and len(w) >= 3]
    if not left:
        return []
    terms = sorted({words[i].lower() for i in left} | {words[i].lower()[:3] for i in left})
    scored = []
    for text in store.search_values(terms):
        value_words = [w for w in _words(text) if len(w) >= 2]
        if len(value_words) < 2:
            continue
        covered_by = {i for i in left if any(_accounts_for(words[i], vw) for vw in value_words)}
        said = {_singular(words[i].lower()) for i in covered_by}
        accounted = sum(1 for vw in value_words if any(_accounts_for(w, vw) for w in said))
        coverage = accounted / len(value_words)
        # Two different words of the question, at least, must point at the value.
        if coverage < MIN_COVERAGE or len(said) < 2:
            continue
        scored.append((len(said), coverage, -len(text), text, covered_by))
    found, taken = [], set()
    for _said, coverage, _length, text, covered_by in sorted(scored, reverse=True):
        # A candidate that only repeats words a better one already accounts for adds nothing.
        if covered_by <= taken:
            continue
        homes = store.find_value(text)
        if not homes:
            continue
        seen: list[str] = []
        for i in sorted(covered_by):
            if words[i].lower() not in [w.lower() for w in seen]:
                seen.append(words[i])
        found.append(ValueMatch(" ".join(seen), text, "words", round(coverage, 2), tuple(homes)))
        taken |= covered_by
        if _said >= WORDS_TO_CLAIM:
            used |= covered_by
    return found


def find_values(store: GraphStore, question: str) -> tuple[list[ValueMatch], set[int]]:
    """The stored values the question refers to, and the positions of the words that led to one.

    In three passes, each taking words the earlier ones left: runs of two or
    more words that are a stored value exactly; values of several words that
    the remaining words account for; and last, single words that are a stored
    value. Single words go last so that "Harvard" alone does not take the first
    word of "Harvard Cross-Enrollment Program".
    """
    words = _words(question)
    used: set[int] = set()
    matches = _exact(store, question, words, used, range(min(MAX_PHRASE, len(words)), 1, -1))
    matches += _by_words(store, words, used)
    matches += _exact(store, question, words, used, range(1, 0, -1))
    # The same value named twice in a question is one reference.
    unique: dict[str, ValueMatch] = {}
    for m in matches:
        unique.setdefault(m.value, m)
    return list(unique.values()), used


def weight(match: ValueMatch) -> float:
    """How much a match counts towards choosing tables.

    A value of several words, a word the question capitalises, or one with a
    digit in it is almost certainly a reference to data. A single lower-case
    word that happens to be a stored value ("key", "student") often is not, and
    counts for much less. A starting rule, to be measured.
    """
    single = len(_words(match.phrase)) == 1
    plain = match.phrase.islower() and match.phrase.isalpha()
    return match.coverage * (0.3 if single and plain else 1.0)


def ground(store: GraphStore, question: str, table_limit: int = TABLES_SUGGESTED) -> Grounding:
    """Ground a question in a graph store."""
    result = Grounding(question=question)
    words = _words(question)
    result.matches, used = find_values(store, question)

    # Tables: one point (or the match's coverage) for each value of the question a table holds, with a
    # little for a value held in many rows; half a point for each word of the question in the table's name.
    score: dict[str, float] = defaultdict(float)
    why: dict[str, list[str]] = defaultdict(list)
    for match in result.matches:
        best: dict[str, ValueHome] = {}
        for home in match.homes:
            if home.table not in best or home.rows > best[home.table].rows:
                best[home.table] = home
        for table, home in best.items():
            score[table] += weight(match)
            why[table].append(f"holds {home.stored!r} in {home.column}")
    content = {_singular(w.lower()) for i, w in enumerate(words) if w.lower() not in _STOP and len(w) >= 3}
    named: set[str] = set()
    schema = store.read_schema()
    for table in schema.tables:
        in_name = {w for w in content if w in {_singular(x) for x in _name_words(table.name)}}
        if in_name:
            score[table.name] += NAME_WORD * len(in_name)
            why[table.name].append("named for " + ", ".join(sorted(in_name)))
            named |= in_name
        in_columns = {w for w in content for c in table.columns if w in {_singular(x) for x in _name_words(c.name)}}
        if in_columns:
            score[table.name] += COLUMN_WORD * len(in_columns)
        named |= in_columns

    ranked = sorted(score.items(), key=lambda item: (-item[1], item[0]))[:table_limit]
    chosen = [name for name, _ in ranked]

    # Joins among the chosen tables, and a linking table for the two best when nothing joins them.
    trusted = [j for j in store.joins() if usable_join(j, 0.8) and j["from_table"] != j["to_table"]]
    if len(chosen) >= 2 and len(chosen) < table_limit:
        first, second = chosen[0], chosen[1]
        direct = any({j["from_table"], j["to_table"]} == {first, second} for j in trusted)
        if not direct:
            neighbours: dict[str, set[str]] = defaultdict(set)
            for j in trusted:
                neighbours[j["from_table"]].add(j["to_table"])
                neighbours[j["to_table"]].add(j["from_table"])
            links = sorted((neighbours[first] & neighbours[second]) - set(chosen))
            if links:
                chosen.append(links[0])
                why[links[0]].append(f"links {first} and {second}")
    result.tables = [(name, round(score.get(name, 0.0), 2), "; ".join(why[name])) for name in chosen]
    inside = set(chosen)
    # Strongest first; a declared join has no confidence and counts as certain.
    among = [j for j in trusted if j["from_table"] in inside and j["to_table"] in inside]
    result.joins = sorted(
        among, key=lambda j: (-(j.get("confidence") or 1.0), j["from_table"], j["from_column"], j["to_table"])
    )
    result.not_found = [
        w
        for i, w in enumerate(words)
        if i not in used and w.lower() not in _STOP and len(w) >= 3 and _singular(w.lower()) not in named
    ]
    return result


def tables_by_name(store: GraphStore, question: str, limit: int = TABLES_SUGGESTED) -> list[str]:
    """Tables chosen from the question's words and the tables' and columns' names alone.

    This is what a solver without the graph's values has to go on. A word in a
    table's name counts for more than one in a column's name. When no name
    shares a word with the question, the first tables by name are returned, so
    that a solver is always shown something.
    """
    content = {_singular(w.lower()) for w in _words(question) if w.lower() not in _STOP and len(w) >= 3}
    scored = []
    for table in store.read_schema().tables:
        in_name = content & {_singular(x) for x in _name_words(table.name)}
        in_columns = content & {_singular(x) for c in table.columns for x in _name_words(c.name)}
        scored.append((-(len(in_name) + 0.25 * len(in_columns)), table.name))
    return sorted(name for _, name in sorted(scored)[:limit])


def describe(grounding: Grounding) -> str:
    """The grounding as a solver is shown it, and as a person reads it."""
    lines = []
    if grounding.matches:
        lines.append("Stored values the question refers to:")
        for m in grounding.matches:
            how = "" if m.how == "exact" else " (found by its words; check it is what is meant)"
            lines.append(f"- {m.phrase!r}{how}:")
            for home in sorted(m.homes, key=lambda h: (-h.rows, h.table, h.column))[:HOMES_SHOWN]:
                lines.append(f"    {home.table}.{home.column} = {home.stored!r} ({home.rows:,} rows)")
            if len(m.homes) > HOMES_SHOWN:
                lines.append(f"    and {len(m.homes) - HOMES_SHOWN} more columns")
    else:
        lines.append("No stored value was found for the question's words.")
    if grounding.joins:
        lines.append("Joins between these tables:")
        for j in grounding.joins[:JOINS_SHOWN]:
            lines.append(f"- {j['from_table']}.{j['from_column']} = {j['to_table']}.{j['to_column']}")
        if len(grounding.joins) > JOINS_SHOWN:
            lines.append(f"- and {len(grounding.joins) - JOINS_SHOWN} more")
    if grounding.not_found:
        lines.append("Words that matched nothing: " + ", ".join(grounding.not_found))
    return "\n".join(lines)
