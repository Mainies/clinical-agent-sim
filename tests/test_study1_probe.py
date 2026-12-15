"""Offline checks for the disposable development audit. Never launch HAPI here."""

from datetime import datetime
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from scripts import study1_fhir_probe as probe


class ProbeTests(unittest.TestCase):
    def test_higher_background_keeps_target_window_fixed(self):
        def series(volume):
            records = probe.fixture("patient", volume, 24, hit=1)
            self.assertEqual(len(records), volume + 1)
            return [r for r in records if r.get("code") == probe.concept("8310-5")]

        temps = series(32)
        self.assertEqual(temps, series(120))
        self.assertEqual(len(temps), 26)
        self.assertEqual([r["effectiveDateTime"] for r in temps if r["valueQuantity"]["value"] >= 38],
                         [probe.stamp(1)])
        self.assertEqual({r["effectiveDateTime"] for r in temps[-2:]}, {probe.stamp(-1), probe.stamp(90)})

    def test_boundary_ties_and_medication_encodings(self):
        rows = {r["id"]: r for r in probe.challenges("test")}
        times = [rows[f"test-t{i}"]["effectiveDateTime"] for i in (9, 10)]
        self.assertNotEqual(*times)
        self.assertEqual(*map(datetime.fromisoformat, times))
        alpha = probe.concept("a", probe.MED)
        completed = [r for r in rows.values() if r.get("status") == "completed"]
        inline = [r for r in completed if r.get("medicationCodeableConcept") == alpha]
        linked = [r for r in completed if "medicationReference" in r]
        self.assertEqual((len(completed), len(inline), len(linked)), (4, 2, 1))
        ref = linked[0]["medicationReference"]["reference"]
        self.assertEqual(rows[ref.split("/")[1]]["code"], alpha)

    def test_prefix_counts_include_whole_page_and_empty_response(self):
        pages = [{"ids": list(range(i, min(81, i + 10)))} for i in range(0, 81, 10)]
        self.assertEqual(probe.prefix_cost(pages, 1), (1, 10))
        self.assertEqual(probe.prefix_cost(pages, 80), (9, 81))
        self.assertEqual(probe.prefix_cost(pages, None), (9, 81))
        self.assertEqual(probe.prefix_cost([{"ids": []}], None), (1, 0))

    def test_both_bounds_and_opaque_continuation(self):
        server = probe.Server("http://127.0.0.1:12345/fhir", Mock())
        link = server.base + "?_getpages=opaque%2Btoken"
        row = dict(id="obs", resourceType="Observation", subject={"reference": "Patient/p"})
        with patch.object(server, "request", side_effect=[
            dict(type="searchset", link=[dict(relation="next", url=link)]),
            dict(type="searchset", entry=[dict(resource=row)], total=1),
        ]) as request:
            pages = server.search("p", probe.BOUNDS)
        query = parse_qs(urlsplit(request.call_args_list[0].args[0]).query)
        self.assertEqual(query["date"], ["ge" + probe.stamp(0), "lt" + probe.stamp(90)])
        self.assertEqual(request.call_args_list[1].args[0], link)
        self.assertEqual([(p["ids"], p["total"]) for p in pages], [([], None), (["obs"], 1)])

    def test_disposable_child_owns_port_and_is_stopped_on_failure(self):
        def start(*args, stdout, **kwargs):
            stdout.write(b"Tomcat started on port 43431 (http)")
            stdout.flush()
            return process

        process = Mock()
        process.poll.return_value = None
        with (patch.object(probe.Path, "is_file", return_value=True),
              patch.object(probe, "_host_java", return_value=True),
              patch.object(probe.subprocess, "Popen", side_effect=start) as launch):
            with self.assertRaisesRegex(RuntimeError, "left the disposable"):
                with probe.disposable_server() as server:
                    self.assertEqual(server.base, "http://127.0.0.1:43431/fhir")
                    server.request("http://127.0.0.1:8088/fhir")
        self.assertIn("--spring.datasource.url=jdbc:h2:mem:study1", launch.call_args.args[0])
        self.assertIn("--server.port=0", launch.call_args.args[0])
        process.terminate.assert_called_once()
        process.wait.assert_called_once()

    def test_host_java_is_preferred_when_supported(self):
        for version, supported in [("1.8", False), ("11.0.27", False), ("17", True), ("21.0.1", True)]:
            result = Mock(returncode=0, stdout=f'openjdk version "{version}"')
            with self.subTest(version=version), patch.object(probe.subprocess, "run", return_value=result):
                self.assertEqual(probe._host_java(), supported)
        with (patch.object(probe, "_host_java", return_value=False),
              patch.object(probe.sys, "platform", "darwin"),
              self.assertRaisesRegex(RuntimeError, "Install Java")):
            probe.prepare_java()

    def test_linux_setup_alone_can_fetch_java_and_pin_its_local_id(self):
        image = "sha256:" + "d" * 64
        with (TemporaryDirectory() as work,
              patch.object(probe, "JRE_PIN", Path(work) / "pin"),
              patch.object(probe, "_host_java", return_value=False),
              patch.object(probe.sys, "platform", "linux"),
              patch.object(probe.subprocess, "run", return_value=Mock(returncode=1)) as run,
              patch.object(probe.subprocess, "check_output", return_value=image + "\n")):
            with self.assertRaisesRegex(RuntimeError, "setup"):
                probe._java_image()
            run.assert_not_called()
            probe.prepare_java()
            run.assert_called_with(["docker", "pull", probe.JRE], check=True)
            run.reset_mock()
            self.assertEqual(probe._java_image(), image)
            run.assert_not_called()

    def test_linux_docker_runs_only_the_war_and_cleans_up_after_timeout(self):
        image = "sha256:" + "a" * 64
        cid = "b" * 64
        process = Mock()
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired("docker", 10), 0]

        def start(cmd, stdout, **kwargs):
            Path(cmd[cmd.index("--cidfile") + 1]).write_text(cid)
            mount = cmd[cmd.index("-v") + 1]
            self.assertTrue(mount.endswith(":/main.war:ro"))
            copy = Path(mount.removesuffix(":/main.war:ro"))
            self.assertNotEqual(copy, probe.WAR)
            self.assertEqual(copy.stat().st_mode & 0o777, 0o444)
            self.assertEqual(copy.read_bytes(), b"public WAR")
            stdout.write(b"Tomcat started on port 8080 (http)")
            stdout.flush()
            return process

        with (TemporaryDirectory() as work,
              patch.object(probe, "WAR", Path(work) / "main.war"),
              patch.object(probe, "_java_image", return_value=image),
              patch.object(probe.os, "getuid", return_value=1000000001),
              patch.object(probe.os, "getgid", return_value=1000000002),
              patch.object(probe.subprocess, "check_output", return_value="127.0.0.1:43432\n") as port,
              patch.object(probe.subprocess, "Popen", side_effect=start) as launch,
              patch.object(probe.subprocess, "run") as cleanup):
            probe.WAR.write_bytes(b"public WAR")
            probe.WAR.chmod(0o600)
            with probe.disposable_server() as server:
                self.assertEqual(server.base, "http://127.0.0.1:43432/fhir")
            port.assert_called_once_with(["docker", "port", cid, "8080/tcp"], text=True, timeout=10)
            self.assertEqual(probe.WAR.stat().st_mode & 0o777, 0o600)
            cmd = launch.call_args.args[0]
            self.assertEqual(cmd[:3], ["docker", "run", "--rm"])
            self.assertEqual(cmd[cmd.index("--pull") + 1], "never")
            self.assertEqual(cmd[cmd.index("--network") + 1], "bridge")
            self.assertEqual(cmd[cmd.index("--publish") + 1], "127.0.0.1::8080")
            self.assertNotIn("--user", cmd)
            self.assertEqual(cmd[cmd.index("--cap-drop") + 1], "ALL")
            self.assertEqual(cmd.count("-v"), 1)
            self.assertIn("--server.port=8080", cmd)
            self.assertIn(image, cmd)
            process.kill.assert_called_once()
            cleanup.assert_called_once_with(["docker", "rm", "-f", cid], capture_output=True, timeout=30)

    def test_docker_port_must_be_one_loopback_binding(self):
        cidfile = Mock()
        cidfile.read_text.return_value = "a" * 64
        for binding in ("0.0.0.0:8080", "127.0.0.1:99999", "127.0.0.1:1\n127.0.0.1:2", ""):
            with self.subTest(binding=binding), patch.object(probe.subprocess, "check_output", return_value=binding):
                with self.assertRaisesRegex(RuntimeError, "loopback"):
                    probe._published_port(cidfile)
