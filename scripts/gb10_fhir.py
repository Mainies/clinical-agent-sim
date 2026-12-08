"""Launch the disposable Stanford chart and verify a real FHIR search."""

import http.client
import json
import os
import subprocess
import sys
import time

JAVA = "-XX:+UseSerialGC -Xms256m -Xmx1024m"


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def ready():
    connection = http.client.HTTPConnection("127.0.0.1", 8080, timeout=4)
    try:
        connection.request(
            "GET", "/fhir/Patient?_count=1", headers={"Accept": "application/fhir+json"}
        )
        response = connection.getresponse()
        if response.status != 200:
            return False, f"HTTP {response.status}"
        bundle = json.loads(response.read())
        if (
            isinstance(bundle, dict)
            and bundle.get("resourceType") == "Bundle"
            and bundle.get("entry")
        ):
            return True, "populated FHIR Bundle"
        return False, "HTTP 200 without a populated search Bundle"
    except (OSError, http.client.HTTPException, ValueError) as exc:
        return False, type(exc).__name__
    finally:
        connection.close()


def launch(image):
    arch = docker("image", "inspect", "--format", "{{.Architecture}}", image)
    platform = os.environ.get("STANFORD_PLATFORM") or f"linux/{arch}"
    host = docker("info", "--format", "{{.Architecture}}")
    print(f"Docker host {host}, chart {platform}", flush=True)
    if host in {"arm64", "aarch64"} and arch == "amd64":
        # An explicit platform selects the image but cannot provide emulation.
        try:
            docker(
                "run",
                "--rm",
                "--platform",
                platform,
                "--entrypoint",
                "/bin/sh",
                image,
                "-c",
                "exit 0",
            )
        except subprocess.CalledProcessError as exc:
            raise SystemExit(
                "Docker could not start the AMD64 shell. Check the Docker error above. "
                "For an exec format error see docs/GB10_MAB2.md for emulation setup."
            ) from exc
    java = os.environ.get("STANFORD_JAVA_OPTIONS", JAVA)
    container = docker(
        "create",
        "--platform",
        platform,
        "-e",
        "JAVA_TOOL_OPTIONS=" + java,
        "-p",
        "127.0.0.1:8080:8080",
        image,
    )
    try:
        docker("start", container)
        for attempt in range(120):
            state = json.loads(
                docker("inspect", "--format", "{{json .State}}", container)
            )
            if not state["Running"]:
                raise RuntimeError(
                    f"Chart exited with code {state['ExitCode']}, OOMKilled={state['OOMKilled']}"
                )
            ok, detail = ready()
            if ok:
                break
            if attempt % 5 == 0:
                print(
                    f"Waiting for FHIR ({detail}, attempt {attempt + 1}/120)",
                    flush=True,
                )
            time.sleep(5)
        else:
            raise RuntimeError(f"Chart never became ready ({detail})")
        print(
            "FHIR ready at http://127.0.0.1:8080/fhir/ (patient search passed). "
            "Leave this terminal open. Ctrl-C stops this chart.",
            flush=True,
        )
        code = docker("wait", container)
        if code != "0":
            raise RuntimeError(f"Chart stopped with exit code {code}")
    except (RuntimeError, subprocess.CalledProcessError):
        subprocess.run(["docker", "logs", "--tail", "40", container], check=False)
        raise
    finally:
        # Only remove the disposable container created by this invocation.
        subprocess.run(["docker", "rm", "-fv", container], check=False)


if __name__ == "__main__":
    try:
        launch(sys.argv[1])
    except KeyboardInterrupt:
        sys.exit(130)
    except (RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
