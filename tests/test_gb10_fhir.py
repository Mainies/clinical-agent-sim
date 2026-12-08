import unittest
from unittest.mock import patch

from scripts import gb10_fhir as fhir


class ChartLaunch(unittest.TestCase):
    @patch.dict(fhir.os.environ, {}, clear=True)
    @patch.object(fhir.subprocess, "run")
    @patch.object(fhir, "docker")
    @patch.object(fhir.time, "sleep")
    @patch.object(fhir, "ready", side_effect=[(False, "starting"), (True, "ready")])
    def test_arm_waits_for_chart(self, probe, sleep, docker, run):
        running = '{"Running":true}'
        docker.side_effect = [
            "amd64",
            "aarch64",
            "sha256:source",
            "sha256:native",
            "owned",
            "",
            running,
            running,
            "0",
        ]
        fhir.launch("image")
        args = docker.call_args_list[4].args
        self.assertIn("linux/arm64", args)
        self.assertIn("sha256:native", args)
        self.assertIn("JAVA_TOOL_OPTIONS=" + fhir.JAVA, args)
        self.assertIn("127.0.0.1:8080:8080", args)
        sleep.assert_called_once()
        run.assert_called_once_with(["docker", "rm", "-fv", "owned"], check=False)

    @patch.object(fhir.subprocess, "run")
    @patch.object(fhir, "docker")
    def test_exit_reports_logs_and_removes_only_owned_container(self, docker, run):
        docker.side_effect = [
            "arm64",
            "arm64",
            "owned",
            "",
            '{"Running":false,"ExitCode":1,"OOMKilled":false}',
        ]
        with self.assertRaisesRegex(RuntimeError, "code 1"):
            fhir.launch("image")
        self.assertEqual(
            run.call_args_list[0].args[0], ["docker", "logs", "--tail", "40", "owned"]
        )
        self.assertEqual(run.call_args.args[0][-1], "owned")

    @patch.object(fhir.http.client, "HTTPConnection")
    def test_readiness_requires_data(self, connection):
        response = connection.return_value.getresponse.return_value
        response.status = 200
        response.read.side_effect = [
            b'{"resourceType":"Bundle"}',
            b'{"resourceType":"Bundle","entry":[{}]}',
        ]
        self.assertFalse(fhir.ready()[0])
        self.assertTrue(fhir.ready()[0])

    @patch.object(fhir.subprocess, "run")
    @patch.object(fhir, "docker")
    def test_native_build_only_copies_packaged_snapshot(self, docker, run):
        docker.side_effect = [
            "sha256:abc",
            "",
            '["java","--class-path","/app/main.war","Main"]',
            "",
            "native",
        ]
        self.assertEqual(fhir.native_chart("original"), "native")
        command = run.call_args.args[0]
        self.assertEqual(command[-1], "-")
        self.assertIn("linux/arm64", command)
        self.assertNotIn("--privileged", command)
        recipe = run.call_args.kwargs["input"]
        self.assertIn("FROM eclipse-temurin:17-jre", recipe)
        self.assertNotIn("RUN ", recipe.split("FROM eclipse-temurin")[0])
        for folder in ("app", "configs", "data"):
            self.assertIn(f"/{folder}/ /{folder}/", recipe)
        self.assertIn(
            'ENTRYPOINT ["java", "--class-path", "/app/main.war", "Main"]', recipe
        )
