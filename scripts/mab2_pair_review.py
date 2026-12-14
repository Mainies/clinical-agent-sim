"""Review saved paired consultations on loopback. Audit traces on demand."""

import argparse
import json
from collections import Counter
from functools import cached_property
from hashlib import sha256
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import zip_longest
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from clinical_sim.mab2_trial_grade import ARMS, _pairs, grade
from scripts.mab2_evidence import analyse

CONFIG = Path(__file__).resolve().parents[1] / "config/mab2-au-tasks.json"
OUTCOMES = {
    (True, True): "Both passed",
    (False, True): "AU gain",
    (True, False): "AU loss",
    (False, False): "Neither passed",
}
HEADERS = [
    "Task",
    "Original passed / scored",
    "AU passed / scored",
    "AU gains",
    "AU losses",
    "Outside paired scoring",
]
AUDIT_FILTERS = {
    "audit": "All questions",
    "no_read": "Pass without successful lookup",
    "no_match": "No matching record¹",
    "earlier": "Earlier only",
    "invalid": "Invalid request",
    "withheld": "Withheld",
    "unread": "Incomplete paging",
    "format": "Format error",
    "incomplete": "Incomplete run",
    "unavailable": "Audit unavailable",
}


AUDIT_COLUMNS = [k for k in AUDIT_FILTERS if k not in ("audit", "unavailable")]
AUDIT_HEADERS = ["Task", "Chart", "Audited / scored", *(AUDIT_FILTERS[k] for k in AUDIT_COLUMNS)]
TRACE_ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, StopIteration)


def flags(row, evidence):
    """An empty-window answer can be valid without a matching measurement."""
    if evidence is None:
        return {"unavailable"}
    conditions = {
        "no_read": row["grade"]["passed"] and evidence.zero_read,
        "no_match": evidence.category == "none" and any(
            value != -1 for value in row["grade"]["reference"]
        ),
        "earlier": evidence.category == "earlier",
        "invalid": evidence.invalid,
        "withheld": evidence.withheld,
        "unread": evidence.unread_pages or evidence.partial_views,
        "format": row["grade"]["status"] == "format",
        "incomplete": row["grade"]["status"] == "incomplete",
    }
    return {key for key, active in conditions.items() if active}


def tool_signature(call):
    if not isinstance(call, dict) or not isinstance(call.get("function"), dict):
        return ("malformed call",)
    fn = call["function"]
    args = fn.get("arguments")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            pass  # Preserve malformed arguments for comparison.
    return fn.get("name"), args


def request_messages(payload):
    """Keep both native Chat Completions messages and Responses input items intact."""
    if "messages" in payload:
        return payload["messages"]
    return {"instructions": payload["instructions"], "input": payload["input"]}


def comparison_points(events):
    """Compare content, ignoring run IDs, provider call IDs and elapsed time."""
    points = []
    for event in events:
        kind = event["kind"]
        if kind == "model_request" and event["call"] == 1:
            points.append(("opening messages", request_messages(event["payload"])))
        elif kind == "policy_decision":
            decision = event["decision"]
            calls = decision.get("tool_calls") if isinstance(decision, dict) else None
            if isinstance(calls, list):
                calls = [tool_signature(call) for call in calls]
            points.append((f"tool choice on call {event['turn']}", calls or []))
        elif kind == "observation":
            points.append((f"rendered result {event['action']}", event["content_sha256"]))
        elif kind == "finished":
            result = event["result"]
            points.append(("stop reason", result["stop_reason"]))
            points.append(("terminal error", result.get("error")))
            points.append(("submitted answer", result.get("answer")))
    return points


def compare(original, adapted):
    differences = []
    if original[0][0] == adapted[0][0] == "opening messages":
        changed = original[0][1] != adapted[0][1]
        differences.append("Opening messages differ." if changed else "Opening messages match.")
        original, adapted = original[1:], adapted[1:]
    for left, right in zip_longest(original, adapted):
        if left == right:
            continue
        if left and right and left[0] == right[0]:
            differences.append(f"First difference after opening at {left[0]}.")
        else:
            differences.append("The traces took different paths at " + (left or right)[0] + ".")
        break
    else:
        differences.append("Recorded tool choices, rendered results, terminal status and answer match.")
    return " ".join(differences)


def family(key):
    return key[0], key[1].split("_", 1)[0]


def verdict(pair):
    scores = tuple(pair.get(arm, {}).get("grade", {}).get("passed") for arm in ARMS)
    return OUTCOMES.get(scores, "Outside paired scoring")


def rate(n, total):
    return f"{n}/{total} ({n / total:.0%})" if total else "0/0 (—)"


def h(value):
    return escape(str(value), quote=True)


def code(value):
    return (
        "<pre>"
        + h(
            value
            if isinstance(value, str)
            else json.dumps(value, indent=2, ensure_ascii=False)
        )
        + "</pre>"
    )


def link(text, **params):
    return f'<a href="/?{h(urlencode(params))}">{h(text)}</a>'


def table(head, rows):
    return (
        "<table><thead><tr>"
        + "".join(f"<th>{h(col)}</th>" for col in head)
        + "</tr></thead><tbody>"
        + "".join(
            "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>"
            for row in rows
        )
        + "</tbody></table>"
    )


def page(title, body):
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{h(title)}</title><style>
    *{{box-sizing:border-box}}body{{margin:2rem auto;padding:0 2rem;max-width:95rem;color:#193449;font:16px/1.45 system-ui,sans-serif}}a{{color:#00696c}}h1{{font-size:1.8rem}}h2{{font-size:1.25rem;margin:2rem 0 .5rem}}table{{width:100%;border-collapse:collapse}}th,td{{border-bottom:1px solid #ccd6da;padding:.6rem;text-align:left;vertical-align:top}}th{{background:#eaf2f2}}nav a{{display:inline-block;margin-right:1rem}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font-size:.88rem;margin:.4rem 0}}details{{margin:.4rem 0}}summary{{cursor:pointer;color:#00696c}}.pair table{{table-layout:fixed}}.pair td,.pair th{{width:50%;border:1px solid #d7dfe2}}.meta{{color:#485e69}}.scroll{{overflow-x:auto}}@media(max-width:640px){{body{{padding:0 .7rem}}}}
    </style><main>{body}</main></html>"""


class Review:
    def __init__(self, trial):
        self.trial = trial.resolve()
        raw = (trial / "plan.json").read_bytes()
        self.pin = sha256(raw).hexdigest()
        plan = json.loads(raw)
        self.model = plan["model"]["model"]
        tasks = json.loads(CONFIG.read_bytes())["suites"]
        self.labels = {
            (s, f): r["label"]
            for s, fs in tasks.items()
            for f, r in fs.items()
            if r["mode"] == "read_only"
        }
        rows = [
            json.loads(line)
            for line in (trial / "results.jsonl").read_bytes().splitlines()
        ]
        found = _pairs(rows)
        self.pairs = {}
        for q in plan["questions"]:
            key = q["suite"], q["id"]
            pair = found.pop(key, {})
            if (
                key in self.pairs
                or family(key) not in self.labels
                or any(r["chart"] != q["chart"] for r in pair.values())
            ):
                raise ValueError("Question or chart differs from the saved trial plan")
            self.pairs[key] = pair
        if found:
            raise ValueError("Unplanned question in the results")

    def summary(self):
        for group, name in self.labels.items():
            pairs = [p for k, p in self.pairs.items() if family(k) == group]
            if not pairs:
                continue
            rates = []
            for arm in ARMS:
                scores = [p[arm]["grade"]["passed"] for p in pairs if arm in p]
                rates.append(rate(scores.count(True), len(scores) - scores.count(None)))
            outcomes = Counter(verdict(p) for p in pairs)
            yield (
                group,
                [
                    name,
                    *rates,
                    outcomes["AU gain"],
                    outcomes["AU loss"],
                    outcomes["Outside paired scoring"],
                ],
            )

    def index(self, group="", show="changed"):
        groups = {"/".join(k) for k in self.labels}
        if group and group not in groups:
            raise ValueError("Unknown task")
        if show in AUDIT_FILTERS:
            return self.audit_page(group, show)
        if show not in ("changed", "gain", "loss", "all"):
            raise ValueError("Unknown filter")
        stats = []
        for k, row in self.summary():
            g = "/".join(k)
            stats.append(
                [
                    link(row[0], group=g, show="all"),
                    h(row[1]),
                    h(row[2]),
                    link(row[3], group=g, show="gain"),
                    link(row[4], group=g, show="loss"),
                    h(row[5]),
                ]
            )
        body = f"<h1>{h(self.model)} · Original vs AU</h1>" + table(HEADERS, stats)
        body += "<p class=meta>Scored consultations include incorrect, malformed and incomplete responses. Missing arms and infrastructure failures are excluded from that arm’s denominator.</p>"
        body += link("Inspect evidence and retrieval failures →", group=group, show="audit")
        name = self.labels[tuple(group.split("/"))] if group else "All tasks"
        body += (
            f"<h2>{h(name)} · questions</h2><nav>"
            + " ".join(
                link(label, group=group, show=value)
                for label, value in [
                    ("Changed pass/fail", "changed"),
                    ("AU gains", "gain"),
                    ("AU losses", "loss"),
                    ("All outcomes", "all"),
                ]
            )
            + " "
            + link("Reset task filter", show=show)
            + "</nav>"
        )
        questions = []
        for i, (key, pair) in enumerate(self.pairs.items()):
            v = verdict(pair)
            if group and "/".join(family(key)) != group:
                continue
            if (
                show == "changed"
                and v not in ("AU gain", "AU loss")
                or show == "gain"
                and v != "AU gain"
                or show == "loss"
                and v != "AU loss"
            ):
                continue
            statuses = [
                h(pair[a]["grade"]["status"]) if a in pair else "Missing" for a in ARMS
            ]
            questions.append(
                [
                    link("/".join(key), q=i, group=group, show=show),
                    h(self.labels[family(key)]),
                    *statuses,
                    h(v),
                ]
            )
        body += f"<p>{len(questions)} questions shown</p>"
        if questions:
            body += table(
                ["Question", "Task", "Original", "AU", "Paired result"], questions
            )
        return page("Paired task results", body)

    def events(self, key, row):
        path = (self.trial / row["trace"]).resolve()
        if not path.is_relative_to(self.trial / "traces") or path.name != "trace.jsonl":
            raise ValueError("Invalid trace location")
        with path.open() as f:
            first = json.loads(next(f))
            expected = {
                "kind": "workspace_context",
                "suite": key[0],
                "task_id": key[1],
                "arm": row["arm"],
                "case_id": row["chart"],
                "plan_sha256": self.pin,
            }
            if any(first.get(k) != v for k, v in expected.items()):
                raise ValueError("Trace belongs to a different consultation")
            events = [first, *(json.loads(line) for line in f)]
        if any(not isinstance(event, dict) for event in events):
            raise ValueError("Malformed trace")
        last = events[-1]
        result = last.get("result", {})
        if (
            last["kind"] != "finished"
            or (result.get("answer") or "") != row["answer"]
            or result.get("status") != row["status"]
        ):
            raise ValueError("Trace and saved result differ")
        return events

    @staticmethod
    def inspect_trace(key, row, events):
        result = events[-1]["result"]
        if any(result[field] != row[field] for field in ("actions", "model_calls", "stop_reason")):
            raise ValueError("Trace counters or stop reason differ")
        failure = {"completed": None, "infrastructure_failure": "infra"}.get(row["status"], row["status"])
        expected = grade(*key, row["grade"]["reference"], row["answer"], failure=failure)
        if expected != row["grade"]:
            raise ValueError("Inconsistent saved grade")
        return analyse(events, *key)

    @cached_property
    def audit(self):
        # Retain only the small diagnostic summaries. Each run is a fixed snapshot
        # of results.jsonl, just like the scores loaded when the viewer opens.
        summaries = {}
        for key, pair in self.pairs.items():
            for arm, row in pair.items():
                if row["grade"]["passed"] is None:
                    continue
                try:
                    summaries[key, arm] = self.inspect_trace(key, row, self.events(key, row))
                except TRACE_ERRORS:
                    summaries[key, arm] = None
        return summaries

    def audit_summary(self):
        for group, label in self.labels.items():
            for arm, title in zip(ARMS, ("Original", "AU"), strict=True):
                counts = Counter()
                scored = 0
                for (key, side), evidence in self.audit.items():
                    if side == arm and family(key) == group:
                        scored += 1
                        counts.update(flags(self.pairs[key][arm], evidence))
                if scored:
                    yield group, [
                        label, title, rate(scored - counts["unavailable"], scored),
                        *(counts[name] for name in AUDIT_COLUMNS),
                    ]

    def audit_page(self, group, show):
        rows = []
        for key, row in self.audit_summary():
            g = "/".join(key)
            rows.append([
                link(row[0], group=g, show="audit"), h(row[1]), h(row[2]),
                *(h(n) for n in row[3:]),
            ])
        body = f"<h1>{h(self.model)} · Evidence audit</h1>"
        body += link("‹ Task scores", group=group, show="all")
        body += '<div class="scroll">' + table(AUDIT_HEADERS, rows) + "</div>"
        body += (
            "<p class=meta>Counts cover scored consultations with replayed traces. Flags can overlap. "
            "A successful empty search counts as a read. ¹At least one value was expected, "
            "but no matching record reached a model request that received a response. "
            "A match checks the birth date or observation code only. Timing, completeness "
            "and clinical interpretation still need review.</p>"
        )
        name = self.labels[tuple(group.split("/"))] if group else "All tasks"
        body += f"<h2>{h(name)} · {h(AUDIT_FILTERS[show])}</h2><nav>"
        body += " ".join(link(label, group=group, show=value) for value, label in AUDIT_FILTERS.items())
        body += " " + link("Reset task filter", show=show) + "</nav>"
        questions = []
        for i, (key, pair) in enumerate(self.pairs.items()):
            if group and group != "/".join(family(key)):
                continue
            issues = set()
            cells = []
            for arm in ARMS:
                if (key, arm) not in self.audit:
                    cells.append("Unscored" if arm in pair else "Missing")
                    continue
                evidence = self.audit[key, arm]
                row = pair[arm]
                problems = flags(row, evidence)
                issues.update(problems)
                details = [evidence.status] if evidence else ["Audit unavailable"]
                details.extend(
                    AUDIT_FILTERS[k] for k in AUDIT_COLUMNS
                    if k in problems and k not in ("format", "incomplete", "no_match")
                )
                cells.append(h(row["grade"]["status"]) + " · " + h(" · ".join(details)))
            if show == "audit" or show in issues:
                questions.append([link("/".join(key), q=i, group=group, show=show), *cells])
        body += f"<p>{len(questions)} questions shown</p>"
        if questions:
            body += table(["Question", "Original", "AU"], questions)
        return page("Evidence audit", body)

    @staticmethod
    def turns(events):
        question = ""
        turns = []
        for e in events:
            kind = e["kind"]
            if kind == "started":
                question = e["question"]
            if kind == "model_request":
                turns.append([])
                turns[-1].append(
                    "<details><summary>Messages sent to model</summary>"
                    + code(request_messages(e["payload"]))
                    + "</details>"
                )
            if not turns:
                continue
            t = turns[-1]
            if kind == "policy_decision":
                decision = e["decision"]
                if not isinstance(decision, dict):
                    t.append("Invalid decision" + code(decision))
                    continue
                calls = decision.get("tool_calls") or []
                if not isinstance(calls, list):
                    t.append("Invalid tool calls" + code(calls))
                    continue
                for call in calls:
                    if not isinstance(call, dict) or not isinstance(call.get("function"), dict):
                        t.append("Invalid call" + code(call))
                        continue
                    fn = call["function"]
                    t.append(
                        "<strong>"
                        + h(fn.get("name", "Tool call"))
                        + "</strong>"
                        + code(fn.get("arguments", ""))
                    )
                if decision.get("content"):
                    t.append(code(decision["content"]))
            elif kind == "tool_result":
                t.append("<div>Tool result · " + h(e["outcome"]) + "</div>")
            elif kind == "observation":
                t.append(
                    "<details><summary>Rendered tool response"
                    + (" · withheld" if e.get("withheld") else "")
                    + "</summary>"
                    + code(e["observation"]["content"])
                    + "</details>"
                )
            elif kind in ("model_failure", "tool_failure"):
                t.append(
                    "<div>"
                    + h(kind)
                    + " · "
                    + h(e.get("error_type", ""))
                    + "</div>"
                )
            elif kind == "model_response":
                choices = e["response"].get("choices") or []
                if choices:
                    t.append(
                        "<small>Finish reason · "
                        + h(choices[0].get("finish_reason", "—"))
                        + "</small>"
                    )
        return question, ["".join(t) for t in turns]

    def question(self, i, group, show):
        if i < 0 or i >= len(self.pairs):
            raise ValueError("Unknown question")
        key, pair = list(self.pairs.items())[i]
        body = (
            link("‹ Task results", group=group, show=show)
            + f"<h1>{h(self.labels[family(key)])}</h1><p>{h('/'.join(key))} · {h(verdict(pair))}</p>"
        )
        columns = []
        question = ""
        turns = []
        comparisons = []
        for arm in ARMS:
            if arm not in pair:
                columns.append("No saved result")
                turns.append([])
                continue
            row = pair[arm]
            cell = (
                f"<strong>{h(row['grade']['status'])}</strong> · {h(row['status'])} · {h(row['stop_reason'])}"
                + code(row["answer"] or "(no submitted answer)")
            )
            cell += f"<small>{h(row['actions'])} actions · {h(row['model_calls'])} model calls</small>"
            try:
                events = self.events(key, row)
                prompt, history = self.turns(events)
                if events[-1]["result"].get("error"):
                    cell += code(events[-1]["result"]["error"])
                if question and question != prompt:
                    raise ValueError("Question differs between arms")
                question = prompt
                try:
                    evidence = self.inspect_trace(key, row, events)
                except TRACE_ERRORS:
                    cell += "<p>Evidence audit unavailable</p>"
                else:
                    comparisons.append(comparison_points(events))
                    cell += f"<p><b>{h(evidence.status)}</b><br>"
                    cell += f"{evidence.records} distinct records delivered · {evidence.last_records} in last answered request<br>"
                    cell += f"{evidence.relevant} matching records · {evidence.last_relevant} in last answered request</p>"
                    if evidence.notes:
                        cell += "<ul>" + "".join(f"<li>{h(note)}</li>" for note in evidence.notes) + "</ul>"
            except TRACE_ERRORS:
                cell += "<p>Trace unavailable or inconsistent with this result.</p>"
                history = []
            columns.append(cell)
            turns.append(history)
        ref = next((r["grade"]["reference"] for r in pair.values()), None)
        body += code(question) + f"<p>Expected answer · <b>{h(ref)}</b></p>"
        if len(comparisons) == 2:
            body += "<p>" + h(compare(*comparisons)) + "</p>"
        rows = [columns]
        for n, both in enumerate(zip_longest(*turns), 1):
            rows.append(
                [
                    f"<b>Model call {n}</b><br>{t}" if t is not None else "—"
                    for t in both
                ]
            )
        body += (
            "<div class=pair>"
            + table(["Original chart", "AU-adapted chart"], rows)
            + "</div>"
        )
        return page("Question traces", body)


def serve(review, port):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            if url.path != "/":
                self.send_error(404)
                return
            query = parse_qs(url.query)
            try:
                group = query.get("group", [""])[0]
                show = query.get("show", ["changed"])[0]
                body = (
                    review.question(int(query["q"][0]), group, show)
                    if "q" in query
                    else review.index(group, show)
                ).encode()
            except ValueError:
                self.send_error(400, "Unknown selection")
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        print(
            f"Open http://127.0.0.1:{server.server_port}/  (Ctrl-C to stop)", flush=True
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trial-dir", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8092)
    parser.add_argument("--summary-only", action="store_true")
    args = parser.parse_args()
    review = Review(args.trial_dir)
    print(" | ".join(HEADERS))
    for _, row in review.summary():
        print(" | ".join(map(str, row)))
    if args.summary_only:
        print(" | ".join(AUDIT_HEADERS))
        for _, row in review.audit_summary():
            print(" | ".join(map(str, row)))
        print("¹ No matching record delivered when at least one value was expected.")
    else:
        serve(review, args.port)


if __name__ == "__main__":
    main()
