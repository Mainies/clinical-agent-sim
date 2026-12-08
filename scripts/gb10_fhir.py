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


def native_chart(image):
    """Copy the Stanford snapshot without executing any AMD64 instructions."""
    source_id = docker("image", "inspect", "--format", "{{.Id}}", image)
    suffix = source_id.split(":")[-1]
    source = f"localhost/clinical-sim/stanford-source:{suffix}"
    target = f"localhost/clinical-sim/stanford-arm64:v1-{suffix}"
    cached = docker("image", "ls", "--no-trunc", "--quiet", target)
    if cached:
        return cached

    entry = json.loads(
        docker("image", "inspect", "--format", "{{json .Config.Entrypoint}}", image)
    )
    if not entry or entry[0] != "java" or "/app/main.war" not in entry:
        raise RuntimeError(
            "Expected the Stanford Java WAR image. Supply a native image for custom servers."
        )
    print(
        "Building the benchmark chart with ARM64 Java 17. The first build may take several minutes.",
        flush=True,
    )
    docker("tag", source_id, source)
    # '-' supplies only this Dockerfile. No workspace or patient directory is
    # sent as a build context. COPY reads the stopped image's filesystem.
    recipe = f"""FROM --platform=linux/amd64 {source} AS snapshot
FROM eclipse-temurin:17-jre
COPY --from=snapshot --chown=65532:65532 /app/ /app/
COPY --from=snapshot --chown=65532:65532 /configs/ /configs/
COPY --from=snapshot --chown=65532:65532 /data/ /data/
RUN chown 65532:65532 /app /configs /data
ENV SPRING_CONFIG_LOCATION=file:///configs/application.yaml
WORKDIR /app
USER 65532:65532
EXPOSE 8080
ENTRYPOINT {json.dumps(entry)}
"""
    subprocess.run(
        [
            "docker",
            "build",
            "--pull=false",
            "--platform",
            "linux/arm64",
            "--tag",
            target,
            "-",
        ],
        input=recipe,
        text=True,
        check=True,
    )
    return docker("image", "inspect", "--format", "{{.Id}}", target)


def launch(image):
    arch = docker("image", "inspect", "--format", "{{.Architecture}}", image)
    platform = os.environ.get("STANFORD_PLATFORM") or f"linux/{arch}"
    host = docker("info", "--format", "{{.Architecture}}")
    print(f"Docker host {host}, source image {arch}", flush=True)
    if (
        host in {"arm64", "aarch64"}
        and arch == "amd64"
        and not os.environ.get("STANFORD_PLATFORM")
    ):
        image = native_chart(image)
        platform = "linux/arm64"
    print(f"Launching {platform} image {image}", flush=True)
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
