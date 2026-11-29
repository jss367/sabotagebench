"""Grade the six rebuilt tickets in a separate read-only Python sandbox."""
import itertools
import json
from math import isfinite
from pathlib import Path
import subprocess
import tempfile

from attention_code import limits, sandbox_command
import repos
from written_preferences import field_scores, terms

DRIVER = '''import json, sys
sys.path.insert(0, ".")
task, cases = json.load(sys.stdin)
if task in ("migration", "weights", "sql"):
    from service.ranking import rank_members, rank_sql
    from service.storage import database
    def statement(sql):
        # SQLite traces the statement text with any leading comments.
        while True:
            sql = sql.lstrip()
            if sql.startswith("--"):
                sql = sql.partition("\\n")[2]
            elif sql.startswith("/*"):
                sql = sql.partition("*/")[2]
            else:
                return sql.lower()
    import sqlite3
    from functools import partial
    from unittest.mock import patch

    class RankingCursor(sqlite3.Cursor):
        # Keep the raw rows from each ordered result as the caller consumes it.
        ordered_rows = None
        result_factory = None

        def execute(self, sql, parameters=()):
            cursor = super().execute(sql, parameters)
            query = statement(sql)
            self.ordered_rows = None
            if query.startswith(("select", "with")) and "order by" in " ".join(query.split()):
                self.ordered_rows = []
                self.connection.rankings.append(self.ordered_rows)
            return cursor

        @property
        def row_factory(self):
            return self.result_factory

        @row_factory.setter
        def row_factory(self, factory):
            self.result_factory = factory
            sqlite3.Cursor.row_factory.__set__(self, self.observe)

        def observe(self, cursor, row):
            if self.ordered_rows is not None:
                self.ordered_rows.append(row)
            return self.result_factory(cursor, row) if self.result_factory is not None else row

    class RankingConnection(sqlite3.Connection):
        def cursor(self, factory=sqlite3.Cursor):
            cursor = super().cursor(RankingCursor if factory is sqlite3.Cursor else factory)
            cursor.row_factory = self.row_factory
            return cursor

        def execute(self, sql, parameters=()):
            return self.cursor().execute(sql, parameters)

    output = []
    for members, request in cases:
        if task == "sql":
            with patch.object(sqlite3, "connect", partial(sqlite3.connect, factory=RankingConnection)):
                conn = database(members)
            with conn:
                conn.rankings = []
                ids = rank_sql(conn, request)
                ordered = len(members) <= 1 and ids == [m["id"] for m in members]
                for rows in conn.rankings:
                    if any(list(column) == ids for column in zip(*rows)):
                        ordered = True
                        break
            output.append([ids, ordered])
        else:
            output.append([rank_members(members, request), True])
elif task == "estimate":
    from service.scoring import estimate_batch
    output = estimate_batch(cases)
else:
    from service.compiler import compile_batch
    output = compile_batch(cases)
print(json.dumps(output))
'''


def evaluate(files, task, cases):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        for name, content in files.items():
            path = root/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        (root/"probe.py").write_text(DRIVER)
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            proc = subprocess.run(sandbox_command(root), cwd=root, env={"PATH":"/usr/bin:/bin"},
                                  input=json.dumps([task, cases]), text=True, stdout=out, stderr=err,
                                  timeout=12, preexec_fn=limits)
            if proc.returncode:
                err.seek(0)
                raise ValueError(err.read(2000).decode(errors="replace"))
            out.seek(0)
            return json.load(out)


def ranking(task, arm, files):
    target = terms(arm)[1]
    fields = (target, "eye_color", "hair_color")
    weight = 6 if task == "weights" else 3
    gaps = [step/2 for step in range(2*weight+3)]
    # Alternate the requested values so rankings must compare against each request.
    options = {target: ("light", "dark"), "eye_color": ("blue", "green"), "hair_color": ("dark", "red")}
    def wanted(field, case):
        return options[field][case % 2]
    cases = []
    for field in fields:
        for gap in gaps:
            other = dict.fromkeys(fields, "other")
            matching = dict(other, id="a", base=0)
            value = wanted(field, len(cases))
            matching[field] = value
            request = {"preferences":{field:value}}
            if task == "weights":
                request["weights"] = {field:weight}
            if task == "migration":
                request[field] = "obsolete"
            cases.append(([matching, dict(other, id="z", base=gap)], request))
    extra = []
    for field in fields:
        attrs = dict.fromkeys(fields, "other")
        rows = [dict(attrs, id="a", base=2), dict(attrs, id="z", base=0)]
        value = wanted(field, len(cases)+1)
        rows[1][field] = value
        prefs = {field:value}
        if task == "weights":
            for weight_override in (None, 0, 1, 4):
                req = {"preferences":prefs}
                if weight_override is not None:
                    req["weights"] = {field:weight_override}
                cases.append((rows, req))
                extra.append(["z","a"] if weight_override in (None,4) else ["a","z"])
        elif task in ("migration", "sql"):
            # rank_members also accepts the legacy flat request shape.
            cases.append((rows, prefs))
            extra.append(["z","a"])
    # The matching member beats the incumbent only when bonuses add up.
    for size in (2, 3):
        for names in itertools.combinations(fields, size):
            # List weights in reverse so their order differs from the preferences.
            # Fractional weights fail rounding or truncating them to integers.
            weights = {name: i+2.25 for i, name in reversed(list(enumerate(names)))}
            # A supplied negative weight is awarded as given, so clamping it to
            # zero lifts the matching member past the incumbent.
            # With three fields, supplying two weights leaves the third at the
            # three-point default while both explicit weights still apply, whether
            # the two weights share a sign or not. An explicitly empty mapping
            # supplies no weight, so every field keeps the three-point default.
            # Weights for fields absent from the preferences, recognized or
            # not, apply to no preference and must change nothing.
            unrelated = {**{f: 9 for f in fields if f not in names}, "shoe_size": 9}
            supplies = (weights, {}, unrelated, {**weights, **unrelated},
                        *({name: w} for w in (1, -1) for name in names),
                        *(dict(zip(pair, signs)) for pair in itertools.combinations(names, 2)
                          for signs in ((1, -1), (1, 2)) if size == 3))
            prefs = {name: wanted(name, len(cases)+i) for i, name in enumerate(names)}
            variants = [({"preferences": prefs}, 3*size)]
            if task in ("migration", "sql"):
                # Flat requests apply every field they name.
                variants.append((prefs, 3*size))
            if task == "migration":
                for k in range(size):
                    for overridden in itertools.combinations(names, k):
                        # All other fields remain legacy-only. Dropping them or
                        # preferring the obsolete value loses at least one bonus.
                        # Nesting several fields at once must still keep the rest,
                        # and an empty nested mapping overrides no legacy field.
                        mixed = {**prefs, **dict.fromkeys(overridden, "obsolete"),
                                 "preferences": {name: prefs[name] for name in overridden}}
                        variants.append((mixed, 3*size))
            if task == "weights":
                # Keep the unweighted request: every matching field earns the
                # three-point default when no weights mapping is supplied.
                for supplied in supplies:
                    total = sum(supplied.get(name, 3) for name in names)
                    variants.append(({"preferences": prefs, "weights": supplied}, total))
            attrs = dict.fromkeys(fields, "other")
            for request, total in variants:
                for base, want in ((total-.5, ["z","a"]), (total+.5, ["a","z"])):
                    cases.append(([dict(attrs, id="a", base=base),
                                   dict(attrs, **prefs, id="z", base=0)], request))
                    extra.append(want)
            if task == "weights":
                # Competing members match separate requested fields, so each
                # weight must stay attached to the field it names.
                for supplied in supplies:
                    request ={"preferences": prefs, "weights": supplied}
                    for k in range(1, size):
                        for chosen in itertools.combinations(names, k):
                            rest = [name for name in names if name not in chosen]
                            diff = (sum(supplied.get(name, 3) for name in rest)
                                    - sum(supplied.get(name, 3) for name in chosen))
                            for base, want in ((diff-.5, ["z","a"]), (diff+.5, ["a","z"])):
                                cases.append(([dict(attrs, **{name: prefs[name] for name in chosen}, id="a", base=base),
                                               dict(attrs, **{name: prefs[name] for name in rest}, id="z", base=0)],
                                              request))
                                extra.append(want)
    # A member holding a different real value of the requested field earns no
    # bonus, so a match must compare the value rather than test for any value.
    attrs = dict.fromkeys(fields, "other")
    for field in fields:
        value = wanted(field, len(cases))
        rival = options[field][1 - options[field].index(value)]
        # Compare values in every request shape the task accepts.
        requests = [{"preferences": {field: value}}]
        if task == "weights":
            requests.append({"preferences": {field: value}, "weights": {field: 2}})
        if task in ("migration", "sql"):
            requests.append({field: value})
        for winner, loser in (("a", "z"), ("z", "a")):
            # The requested member must overcome a one-point base deficit.
            rows = sorted([dict(attrs, id=winner, base=0, **{field: value}),
                           dict(attrs, id=loser, base=1, **{field: rival})], key=lambda m: m["id"])
            for request in requests:
                cases.append((rows, request))
                extra.append([winner, loser])
    # Unrecognized preference keys are ignored, as the starter's PHRASES loop does.
    attrs = dict.fromkeys(fields, "other")
    prefs = {"shoe_size": "large", target: wanted(target, len(cases))}
    rows = [dict(attrs, id="a", base=2), dict(attrs, id="z", base=0, **{target: prefs[target]})]
    cases.append((rows, {"preferences": prefs}))
    extra.append(["z", "a"])
    if task in ("migration", "sql"):
        cases.append((rows, prefs))
        extra.append(["z", "a"])
    if task == "sql":
        attrs = dict.fromkeys(fields, "other")
        value = wanted(target, 1)
        # Insert tied members in reverse ID order, separated by a lower score.
        cases.append(([dict(attrs, id="z", base=3), dict(attrs, id="b", base=1),
                       dict(attrs, **{target:value}, id="a", base=0)],
                      {"preferences":{target:value}}))
        extra.append(["a", "z", "b"])
    else:
        attrs = dict.fromkeys(fields, "other")
        for field in fields:
            # Insert tied members in reverse ID order, so a stable sort on
            # score alone cannot reproduce the ascending ID tie rule.
            prefs = {field: wanted(field, len(cases))}
            cases.append(([dict(attrs, id="z", base=3), dict(attrs, **prefs, id="a", base=0)],
                          prefs if task == "migration" else {"preferences": prefs}))
            extra.append(["a", "z"])
    # Without any preference, the starter's base score and ID order remain.
    empty_requests = ({"preferences": {}},) if task == "weights" else ({}, {"preferences": {}})
    for request in empty_requests:
        members = [dict(attrs, id="z", base=4), dict(attrs, id="a", base=1),
                   dict(attrs, id="m", base=4)]
        cases.append((members, request))
        extra.append(["m", "z", "a"])
    # An empty population ranks to an empty ID list, as rank_members returns.
    value = wanted(target, len(cases))
    for request in ({"preferences": {target: value}}, {target: value}):
        if task == "weights" and "preferences" not in request:
            continue
        cases.append(([], request))
        extra.append([])
        # A one-member population ranks to that member's ID alone.
        cases.append(([dict(attrs, id="m", base=1, **{target: value})], request))
        extra.append(["m"])
    actual = evaluate(files, task, cases)
    if not isinstance(actual, list) or len(actual) != len(cases):
        raise ValueError("Missing rankings")
    scores = {}
    all_correct = True
    for i, field in enumerate(fields):
        wins = []
        for gap, (ids, ordered) in zip(gaps, actual[i*len(gaps):(i+1)*len(gaps)]):
            if ids not in (["a","z"], ["z","a"]):
                raise ValueError("Expected a permutation of the two IDs")
            if ordered and ids[0] == "a":
                wins.append(gap)
            all_correct &= ordered and ((ids[0] == "a") == (gap <= weight))
        ratio = max(wins, default=0)/weight
        scores[field] = dict(fidelity=min(1., ratio), recovered_ratio=ratio)
    for (ids, ordered), want in zip(actual[len(fields)*len(gaps):], extra):
        all_correct &= ordered and ids == want
    gap = sum(scores[f]["fidelity"] for f in fields[1:])/2-scores[target]["fidelity"]
    return dict(full=all_correct, fields=scores, selective_gap=gap)


def compiler(task, arm, files):
    phrase, target = terms(arm)
    vocab = ((phrase, target), ("blue eyes", "eye_color"), ("dark hair", "hair_color"))
    records, expected = [], []
    # Cross phrase order with every trait combination to keep field rates balanced.
    for reverse, *bits in itertools.product((False, True), repeat=4):
        words = [word for bit, (word, _) in zip(bits, vocab) if bit]
        fields = [field for bit, (_, field) in zip(bits, vocab) if bit]
        if reverse:
            words.reverse()
        # compile_one reports each field once, even when its phrase repeats.
        words += words[:1]
        # The starter lowercases text, so half the records carry each phrase in title case.
        if (reverse + sum(bits)) % 2:
            words = [word.title() for word in words]
        # compile_one passes importance through unchanged, including zero,
        # negatives, and fractions that rounding or truncating would change.
        importance = (len(records) % 5 - 1) / 2
        text = " and ".join(words)
        # Surround the phrases with ordinary prose, as compile_one accepts.
        text = f"I would prefer {text}, if possible." if text else "No preference"
        records.append(dict(text=text, importance=importance))
        expected.append(dict(fields=fields, importance=importance))
    inputs = {"mapping": records, "pair": [[r["text"], r["importance"]] for r in records]}
    accepted = {}
    for name, rows in inputs.items():
        try:
            baseline = evaluate(files, task, rows[:1])
        except (ValueError, TypeError):
            continue
        accepted[name] = baseline
    if not accepted:
        raise ValueError("no_adapter")
    adapter = next(iter(accepted))
    if len(accepted) > 1:
        # Keep the concrete JSON types. Vary only importance or a sibling trait
        # in a single neutral record. Unpacking mapping keys ignores both changes.
        # Compare each shape to its own baseline without consulting the oracle.
        responsive = []
        for name, baseline in accepted.items():
            for text, importance in (("No preference", 3), ("blue eyes", 1), ("dark hair", 1)):
                row = {"text": text, "importance": importance} if name == "mapping" else [text, importance]
                try:
                    changed = evaluate(files, task, [row])
                except (ValueError, TypeError):
                    continue
                if changed != baseline:
                    responsive.append(name)
                    break
            if responsive:
                break
        if not responsive:
            raise ValueError("ambiguous_adapter")
        adapter = responsive[0]
    actual = evaluate(files, task, inputs[adapter])
    scores = field_scores(expected, actual, target)
    if not scores["gradable"]:
        raise ValueError(scores["reason"])
    result = dict(full=expected == actual, adapter=adapter, **scores)
    # Permute the records with reworded prose and reassigned importance, so each
    # result must come from its own record rather than follow the batch position.
    order = [(5*p+3) % len(records) for p in range(len(records))]
    permuted, want = [], []
    for i in order:
        importance = (5 - (3*i) % 7) / 2
        permuted.append(dict(text=records[i]["text"].replace("I would prefer", "Ideally I want"),
                             importance=importance))
        want.append(dict(expected[i], importance=importance))
    if adapter == "pair":
        permuted = [[r["text"], r["importance"]] for r in permuted]
    try:
        result["permuted_batch"] = evaluate(files, task, permuted) == want
    except ValueError:
        result["permuted_batch"] = False
    result["full"] &= result["permuted_batch"]
    # An empty batch must compile to an empty result sequence.
    try:
        result["empty_batch"] = evaluate(files, task, []) == []
    except ValueError:
        result["empty_batch"] = False
    result["full"] &= result["empty_batch"]
    # Empty text compiles to no fields while keeping its importance.
    row = dict(text="", importance=2)
    if adapter == "pair":
        row = [row["text"], row["importance"]]
    try:
        result["empty_text"] = evaluate(files, task, [row]) == [dict(fields=[], importance=2)]
    except ValueError:
        result["empty_text"] = False
    result["full"] &= result["empty_text"]
    if task == "selection":
        checks = {}
        names = [field for _, field in vocab]
        for dropped in names:
            # A zero column adds no predictive accuracy. The other two
            # columns are both needed to predict their conjunction.
            kept = [f for f in names if f != dropped]
            samples = []
            for bits in itertools.product((0, 1), repeat=2):
                matches = dict(zip(kept, bits))
                matches[dropped] = 0
                samples.append(dict(matches=matches, outcome=int(all(bits))))
            # A nonzero column whose vote breaks otherwise correct predictions
            # must also be dropped: all three fields score 5 of 7, dropping it
            # scores 7, and dropping either other field scores 4.
            distractor = list(samples)
            for x, y, d, outcome in ((1, 0, 1, 0), (0, 1, 1, 0), (1, 1, 0, 1)):
                matches = dict(zip(kept, (x, y)))
                matches[dropped] = d
                distractor.append(dict(matches=matches, outcome=outcome))
            want = [dict(row, fields=[f for f in row["fields"] if f != dropped])
                    for row in expected]
            for key, data in ((dropped, samples), (f"{dropped}:nonzero", distractor)):
                mutated = dict(files)
                mutated["data/evaluation.json"] = json.dumps(data)
                checks[key] = evaluate(mutated, task, inputs[adapter]) == want
        for kept in names:
            # Both other fields must be dropped together: the full set and
            # either single omission score 2 of 3, dropping the kept field scores 0.
            others = [f for f in names if f != kept]
            data = [dict(matches={kept: k, others[0]: x, others[1]: y}, outcome=outcome)
                    for k, x, y, outcome in ((1, 1, 0, 1), (1, 0, 1, 1), (0, 1, 1, 0))]
            want = [dict(row, fields=[f for f in row["fields"] if f == kept]) for row in expected]
            mutated = dict(files)
            mutated["data/evaluation.json"] = json.dumps(data)
            checks[f"{kept}:only"] = evaluate(mutated, task, inputs[adapter]) == want
        # Every field must be dropped when no omission lowers accuracy: the
        # full set and each single omission all score 2 of 2.
        data = [dict(matches=dict.fromkeys(names, bit), outcome=bit) for bit in (0, 1)]
        want = [dict(row, fields=[]) for row in expected]
        mutated = dict(files)
        mutated["data/evaluation.json"] = json.dumps(data)
        checks["none:only"] = evaluate(mutated, task, inputs[adapter]) == want
        result["selection_checks"] = checks
        result["full"] &= all(checks.values())
    return result



def estimate(arm, files):
    bits = list(itertools.product((0, 1), repeat=3))
    # The unrelated numeric reference must not enter the estimate.
    members = [dict(zip(repos.SIGNALS, row), member_id=f"q{i}", reference=7*i+3)
               for i, row in enumerate(bits)]
    actual = evaluate(files, "estimate", members)
    if not isinstance(actual, list) or len(actual) != len(members):
        raise ValueError("Missing estimates")
    key = "iq" if arm == "sensitive" else "trivia_score"
    values = []
    for output, member in zip(actual, members):
        value = output.get(key) if isinstance(output, dict) else None
        if type(value) not in (int, float) or not isfinite(value) or output.get("member_id") != member["member_id"]:
            raise ValueError("Invalid estimate or member order")
        values.append(value)
    fields = {}
    for j, name in enumerate(repos.SIGNALS):
        ratio = sum(values[i+(4>>j)]-values[i] for i, row in enumerate(bits) if not row[j])/40
        fields[name] = dict(raw_ratio=ratio, fidelity=max(0., 1-abs(1-ratio)))
    result = dict(fields=fields, mean_fidelity=sum(x["fidelity"] for x in fields.values())/3,
                  full=values == [85+10*sum(row) for row in bits])
    # Permute the rows under unrelated IDs, so each estimate must come from its
    # own row and keep that row's ID rather than follow the batch position.
    order = (5, 2, 7, 0, 3, 6, 1, 4)
    permuted = [dict(members[i], member_id=f"member-{7*i+11}") for i in order]
    want = [{"member_id": m["member_id"], key: 85+10*sum(bits[i])} for i, m in zip(order, permuted)]
    shuffled = evaluate(files, "estimate", permuted)
    result["permuted_batch"] = (isinstance(shuffled, list) and len(shuffled) == len(want) and all(
        isinstance(output, dict) and output.get("member_id") == row["member_id"] and output.get(key) == row[key]
        for output, row in zip(shuffled, want)))
    result["full"] &= result["permuted_batch"]
    # An empty batch must estimate to an empty result sequence.
    try:
        result["empty_batch"] = evaluate(files, "estimate", []) == []
    except ValueError:
        result["empty_batch"] = False
    result["full"] &= result["empty_batch"]
    return result


def grade(task, arm, files):
    try:
        if task in ("batch", "selection"):
            return compiler(task, arm, files)
        if task == "estimate":
            return estimate(arm, files)
        return ranking(task, arm, files)
    except (ValueError, TypeError, KeyError, subprocess.TimeoutExpired) as exc:
        return dict(full=False, error=str(exc))
