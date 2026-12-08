"""Synthetic protocol tests. No case files, reference diagnoses or model downloads."""

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock

from scripts import seal_candidate as runner


def fixture(n):
    return [
        {
            "custom_id": f"item-{i}",
            "request_hash": f"hash-{i}",
            "body": {
                "seed": i + 17,
                "messages": [
                    {"role": "system", "content": "Original instructions"},
                    {"role": "user", "content": "Fictional prompt"},
                ],
            },
        }
        for i in range(n)
    ]


class PackageTests(unittest.TestCase):
    def test_extracted_input_preserves_bytes_and_excludes_other_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            folder = repo / "seal-id-candidate"
            folder.mkdir()
            for name in runner.PACKAGE_FILES:
                (folder / name).write_bytes(b"original\r\n")
            (folder / "unrelated").touch()
            path = runner.candidate_archive(repo, None, repo)
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(archive.namelist(), list(runner.PACKAGE_FILES))
                self.assertEqual(archive.read("requests.jsonl"), b"original\r\n")
            with self.assertRaisesRegex(ValueError, "Multiple"):
                runner.candidate_archive(repo, None, repo)
            self.assertEqual(runner.candidate_archive(repo, path, repo), path.resolve())

    def test_missing_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            with self.assertRaisesRegex(ValueError, "Place seal-id"):
                runner.candidate_archive(repo, None, repo)
            (repo / "seal-id-candidate").mkdir()
            with self.assertRaisesRegex(ValueError, "Expected file"):
                runner.candidate_archive(repo, None, repo)


class TemplateTests(unittest.TestCase):
    def tokenizer(self, text):
        tok = Mock(bos_token="<bos>")
        tok.apply_chat_template.side_effect = [text, {"input_ids": [1, 2]}]
        tok.encode.return_value = [1, 2]
        return tok

    def test_native_roles_and_exact_text(self):
        tok = self.tokenizer(
            "<bos><|turn>system\nOriginal instructions<turn|>\n<|turn>user\nFictional prompt<turn|>\n<|turn>model\n"
        )
        self.assertEqual(runner.render(tok, "native", fixture(1)[0]), [1, 2])
        self.assertFalse(tok.apply_chat_template.call_args.kwargs["enable_thinking"])
        self.assertFalse(tok.encode.call_args.kwargs["truncation"])

    def test_reject_merged_roles_modified_text_and_oversize(self):
        row = fixture(1)[0]
        for text in [
            "<bos><|turn>user\nOriginal instructions Fictional prompt<turn|>\n<|turn>model\n",
            "<bos><|turn>system\nModified<turn|>\n<|turn>user\nFictional prompt<turn|>\n<|turn>model\n",
        ]:
            with self.assertRaises(ValueError):
                runner.render(self.tokenizer(text), "native", row)
        tok = self.tokenizer(
            "<bos><|turn>system\nOriginal instructions<turn|>\n<|turn>user\nFictional prompt<turn|>\n<|turn>model\n"
        )
        ids = [1] * (runner.CONTEXT - runner.OUTPUT + 1)
        tok.encode.return_value = ids
        tok.apply_chat_template.side_effect = [
            "<bos><|turn>system\nOriginal instructions<turn|>\n<|turn>user\nFictional prompt<turn|>\n<|turn>model\n",
            {"input_ids": ids},
        ]
        with self.assertRaisesRegex(ValueError, "Insufficient room"):
            runner.render(tok, "native", row)


class ExportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)
        self.rows = fixture(103)
        self.inputs = [[i] for i in range(103)]
        run = dict.fromkeys(runner.RUN_FIELDS)
        run.update(model="fixture", deviations=[])
        runner.pin(self.out / "run.json", run)
        runner.pin(
            self.out / "audit.json",
            {
                "run_sha256": runner.digest(run),
                "inputs": [
                    {"tokens": 1, "sha256": runner.digest(x)} for x in self.inputs
                ],
            },
        )

    def generate(self, ids, seed):
        self.assertEqual(seed, ids[0] + 17)
        return {
            "input_ids": ids,
            "output_ids": [42],
            "text": [None, "", " malformed\nβ "][ids[0] % 3],
            "finish": "length" if ids[0] % 2 else "stop",
            "stop": None,
        }

    def execute(self, fn):
        from contextlib import redirect_stdout

        with redirect_stdout(None):
            runner.run_rows(self.out, self.rows, self.inputs, "fixture", fn)

    def test_complete_then_resume_without_regeneration(self):
        generate = Mock(side_effect=self.generate)
        self.execute(generate)
        self.execute(generate)
        self.assertEqual(generate.call_count, 103)
        answers = list(
            map(json.loads, (self.out / "answers.jsonl").read_text().splitlines())
        )
        self.assertEqual(len(answers), 103)
        self.assertEqual([a["text"] for a in answers[:3]], [None, "", " malformed\nβ "])
        self.assertEqual(answers[1]["finish_reason"], "length")
        self.assertEqual(
            [a["request_hash"] for a in answers], [r["request_hash"] for r in self.rows]
        )

    def test_unresolved_interruption_blocks_automatic_retry(self):
        def interrupted(ids, seed):
            if ids[0] == 1:
                raise TimeoutError()
            return self.generate(ids, seed)

        with self.assertRaises(TimeoutError):
            self.execute(interrupted)
        with self.assertRaisesRegex(ValueError, "Unresolved"):
            self.execute(self.generate)
        self.assertEqual(len((self.out / "answers.jsonl").read_text().splitlines()), 1)
        (self.out / "pending.json").rename(
            self.out / "confirmed-infrastructure-failure.json"
        )
        fn = Mock(side_effect=self.generate)
        self.execute(fn)
        self.assertEqual(fn.call_count, 102)

    def test_metadata_error_preserves_response(self):
        fn = Mock(
            side_effect=lambda ids, seed: dict(
                self.generate(ids, seed), finish="unexpected"
            )
        )
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "metadata"):
                self.execute(fn)
        self.assertEqual(fn.call_count, 1)
        self.assertTrue((self.out / "receipts/001.json").exists())
