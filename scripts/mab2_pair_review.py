"""Review saved paired consultations on loopback. Read a trace only when selected."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import zip_longest
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from clinical_sim.mab2_trial_grade import ARMS, _pairs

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
        if (
            group
            and group not in groups
            or show not in ("changed", "gain", "loss", "all")
        ):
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

    def trace(self, key, row):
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
            question = ""
            turns = []
            last = first
            for line in f:
                e = json.loads(line)
                last = e
                kind = e["kind"]
                if kind == "started":
                    question = e["question"]
                if kind == "model_request":
                    turns.append([])
                    turns[-1].append(
                        "<details><summary>Messages sent to model</summary>"
                        + code(e["payload"].get("messages", []))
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
                    for call in decision.get("tool_calls") or []:
                        fn = call.get("function", {})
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
            result = last.get("result", {})
            if (
                last["kind"] != "finished"
                or (result.get("answer") or "") != row["answer"]
                or result.get("status") != row["status"]
            ):
                raise ValueError("Trace and saved result differ")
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
                prompt, history = self.trace(key, row)
                if question and question != prompt:
                    raise ValueError("Question differs between arms")
                question = prompt
            except (OSError, ValueError, KeyError, StopIteration):
                cell += "<p>Trace unavailable or inconsistent with this result.</p>"
                history = []
            columns.append(cell)
            turns.append(history)
        ref = next((r["grade"]["reference"] for r in pair.values()), None)
        body += code(question) + f"<p>Expected answer · <b>{h(ref)}</b></p>"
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
    if not args.summary_only:
        serve(review, args.port)


if __name__ == "__main__":
    main()
