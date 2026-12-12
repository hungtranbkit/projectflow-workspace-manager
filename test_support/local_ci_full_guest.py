"""Fail-closed full-suite guest contract for the approved local-CI runner.

The trusted runner must inject a private attestation after it starts the
per-job nested daemon. This module never invents that attestation: it checks
the runner file, probes the actual daemon for its engine ID, creates the B09
owner manifest from that observed identity, then reuses the B09 verifier.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import time
from typing import Callable
import xml.etree.ElementTree as ET

from test_support.docker_test_safety import (
    DockerTestOwnershipError,
    DockerTestOwner,
    load_verified_docker_test_owner,
)


SHA = re.compile(r"[0-9a-f]{40}\Z")
RUN_ID = re.compile(r"pf-ci-[0-9a-f]{16}\Z")
RUNNER_ID = "projectflow-local-ci"
ATTESTATION_SCHEMA = 1
OWNER_FILENAME = "docker-owner.json"
PREFLIGHT_TIMEOUT = 5 * 60
FULL_TEST_TIMEOUT = 50 * 60  # keep the guest below the installed controller's 60-minute cap


class GuestQualificationError(RuntimeError):
    """The current guest cannot prove its runner, source, or daemon identity."""


def _read_private_attestation(path: Path, *, uid: int) -> dict:
    try:
        directory = path.parent.lstat()
        file_info = path.lstat()
        if stat.S_ISLNK(directory.st_mode) or not stat.S_ISDIR(directory.st_mode):
            raise GuestQualificationError("runner attestation directory is not a real directory")
        if stat.S_ISLNK(file_info.st_mode) or not stat.S_ISREG(file_info.st_mode):
            raise GuestQualificationError("runner attestation is not a regular file")
        if directory.st_uid != uid or stat.S_IMODE(directory.st_mode) != 0o700:
            raise GuestQualificationError("runner attestation directory must be mode 0700 and runner-owned")
        if file_info.st_uid != uid or stat.S_IMODE(file_info.st_mode) != 0o400 or file_info.st_size > 8192:
            raise GuestQualificationError("runner attestation must be mode 0400, runner-owned, and bounded")
        if path.parent.resolve(strict=True) != path.parent:
            raise GuestQualificationError("runner attestation directory path must not contain symlinks")
        value = json.loads(path.read_text(encoding="utf-8"))
    except GuestQualificationError:
        raise
    except (OSError, ValueError, TypeError) as exc:
        raise GuestQualificationError("runner attestation could not be read safely") from exc
    if not isinstance(value, dict):
        raise GuestQualificationError("runner attestation must be a JSON object")
    return value


def _validate_attestation(value: dict, env: dict[str, str]) -> dict:
    run_id = value.get("run_id")
    endpoint = value.get("docker_endpoint")
    if value.get("schema_version") != ATTESTATION_SCHEMA or value.get("runner") != RUNNER_ID:
        raise GuestQualificationError("unsupported or untrusted local-CI attestation")
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise GuestQualificationError("attestation does not contain a controller-issued run identity")
    if value.get("container") != run_id or value.get("container_label") != "owned":
        raise GuestQualificationError("attestation does not bind the exact runner-owned CI container")
    if env.get("PROJECTFLOW_LOCAL_CI_RUN_ID") != run_id:
        raise GuestQualificationError("local-CI run ID does not match the runner attestation")
    if not isinstance(endpoint, str) or not endpoint.startswith("unix://"):
        raise GuestQualificationError("attestation has no dedicated Unix Docker endpoint")
    for key in ("head_sha", "base_sha", "tested_commit", "tested_tree"):
        if not isinstance(value.get(key), str) or not SHA.fullmatch(value[key]):
            raise GuestQualificationError(f"attestation has an invalid {key}")
    if not isinstance(value.get("pr"), int) or value["pr"] <= 0:
        raise GuestQualificationError("attestation has an invalid PR number")
    return value


def _verify_checkout(repo: Path, attestation: dict, *, runner: Callable) -> dict:
    def git(*args: str) -> str:
        try:
            result = runner(["git", *args], cwd=repo, capture_output=True, text=True,
                            timeout=5, check=False)
        except Exception as exc:
            raise GuestQualificationError("could not inspect the exact source checkout") from exc
        if result.returncode != 0:
            raise GuestQualificationError("could not inspect the exact source checkout")
        return result.stdout.strip()

    commit = git("rev-parse", "HEAD")
    tree = git("rev-parse", "HEAD^{tree}")
    dirty = git("status", "--porcelain", "--untracked-files=all")
    if commit != attestation["tested_commit"] or tree != attestation["tested_tree"] or dirty:
        raise GuestQualificationError("checkout does not match the attested clean source commit and tree")
    return {
        "pr": attestation["pr"],
        "pr_head_sha": attestation["head_sha"],
        "base_sha": attestation["base_sha"],
        "tested_commit": commit,
        "tested_tree": tree,
    }


def _create_owner_manifest(
    attestation_path: Path,
    attestation: dict,
    env: dict[str, str],
    *,
    runner: Callable,
    owner_loader: Callable,
    docker_lookup: Callable,
    uid: int,
) -> tuple[dict[str, str], DockerTestOwner]:
    endpoint = attestation["docker_endpoint"]
    if env.get("DOCKER_HOST") != endpoint:
        raise GuestQualificationError("DOCKER_HOST is not the endpoint attested by the runner")
    socket_path = Path(endpoint[len("unix://"):])
    if not socket_path.is_absolute():
        raise GuestQualificationError("attested Docker socket path must be absolute")
    root = attestation_path.parent.resolve(strict=True)
    try:
        socket_info = socket_path.lstat()
        if stat.S_ISLNK(socket_info.st_mode) or not stat.S_ISSOCK(socket_info.st_mode):
            raise GuestQualificationError("attested Docker endpoint is not a Unix socket")
        if socket_info.st_uid != uid or stat.S_IMODE(socket_info.st_mode) != 0o600:
            raise GuestQualificationError("attested Docker socket must be mode 0600 and runner-owned")
        socket_path.resolve(strict=True).relative_to(root)
    except GuestQualificationError:
        raise
    except (OSError, ValueError) as exc:
        raise GuestQualificationError("attested Docker socket is outside the private per-run directory") from exc

    docker_bin = env.get("PROJECTFLOW_TEST_DOCKER_BIN")
    discovered_docker = docker_lookup("docker")
    if (not docker_bin or not Path(docker_bin).is_absolute() or not discovered_docker
            or Path(docker_bin).resolve() != Path(discovered_docker).resolve()):
        raise GuestQualificationError("runner must provide an absolute Docker CLI path")
    try:
        probe = runner([docker_bin, "--host", endpoint, "info", "--format", "{{.ID}}"],
                       capture_output=True, text=True, timeout=5, check=False)
    except Exception as exc:
        raise GuestQualificationError("the actual per-run Docker daemon could not be queried") from exc
    engine_id = probe.stdout.strip()
    if probe.returncode != 0 or not engine_id or len(engine_id) > 256:
        raise GuestQualificationError("the actual per-run Docker daemon returned no engine identity")

    owner_path = attestation_path.parent / OWNER_FILENAME
    owner_manifest = {
        "run_id": attestation["run_id"],
        "endpoint": endpoint,
        "engine_id": engine_id,
        "schema_version": ATTESTATION_SCHEMA,
        "runner": RUNNER_ID,
        "container": attestation["container"],
        "container_label": attestation["container_label"],
        "pr": attestation["pr"],
        "head_sha": attestation["head_sha"],
        "base_sha": attestation["base_sha"],
        "tested_commit": attestation["tested_commit"],
        "tested_tree": attestation["tested_tree"],
    }
    try:
        fd = os.open(owner_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(owner_manifest, stream, sort_keys=True)
            stream.write("\n")
        os.chmod(owner_path, 0o600)
    except FileExistsError as exc:
        raise GuestQualificationError("refusing to reuse an existing Docker owner manifest") from exc
    except OSError as exc:
        raise GuestQualificationError("could not write the private Docker owner manifest") from exc

    docker_env = dict(env)
    docker_env.update({
        "PROJECTFLOW_TEST_DOCKER_RUN_ID": attestation["run_id"],
        "PROJECTFLOW_TEST_DOCKER_ENDPOINT": endpoint,
        "PROJECTFLOW_TEST_DOCKER_OWNER_FILE": str(owner_path),
    })
    try:
        if owner_loader is load_verified_docker_test_owner:
            owner = owner_loader(docker_env, runner=runner, docker_bin=docker_bin, uid=uid)
        else:
            owner = owner_loader(docker_env)
    except DockerTestOwnershipError as exc:
        raise GuestQualificationError("B09 owner verification rejected the runner daemon") from exc
    if owner is None or owner.run_id != attestation["run_id"] or owner.endpoint != endpoint or owner.engine_id != engine_id:
        raise GuestQualificationError("verified Docker owner does not match the runner attestation")
    return docker_env, owner


def _junit_counts(path: Path) -> dict:
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as exc:
        raise GuestQualificationError("full test suite did not produce readable JUnit XML") from exc
    cases = list(root.iter("testcase"))
    if not cases:
        raise GuestQualificationError("full test suite JUnit XML contains no test cases")
    failures = sum(case.find("failure") is not None for case in cases)
    errors = sum(case.find("error") is not None for case in cases)
    skipped = sum(case.find("skipped") is not None for case in cases)
    return {"tests": len(cases), "failures": failures, "errors": errors, "skipped": skipped}


def _write_receipt(path: Path, receipt: dict) -> None:
    tmp = path.with_suffix(".tmp")
    with tmp.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2, sort_keys=True)
        stream.write("\n")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def _file_sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_full_suite(
    repo: Path,
    evidence_root: Path,
    environ: dict[str, str],
    *,
    runner: Callable = subprocess.run,
    owner_loader: Callable = load_verified_docker_test_owner,
    docker_lookup: Callable = shutil.which,
    preflight_runner: Callable | None = None,
    suite_runner: Callable | None = None,
    uid: int | None = None,
    clock: Callable = time.time,
) -> tuple[int, Path]:
    """Verify guest identity, run the declared full suite, and write one receipt."""
    current_uid = os.getuid() if uid is None else uid
    candidate_id = environ.get("PROJECTFLOW_LOCAL_CI_RUN_ID", "unqualified")
    directory_name = candidate_id if RUN_ID.fullmatch(candidate_id) else "unqualified"
    evidence_dir = evidence_root / directory_name
    try:
        if not evidence_root.is_absolute():
            raise GuestQualificationError("private evidence root must be absolute")
        evidence_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        root_info = evidence_root.lstat()
        if (stat.S_ISLNK(root_info.st_mode) or not stat.S_ISDIR(root_info.st_mode)
                or root_info.st_uid != current_uid or stat.S_IMODE(root_info.st_mode) != 0o700):
            raise GuestQualificationError("evidence root must be mode 0700 and runner-owned")
        evidence_dir.mkdir(mode=0o700)
        evidence_info = evidence_dir.lstat()
        if evidence_info.st_uid != current_uid or stat.S_IMODE(evidence_info.st_mode) != 0o700:
            raise GuestQualificationError("per-run evidence directory must be mode 0700 and runner-owned")
    except FileExistsError as exc:
        raise GuestQualificationError("per-run evidence directory already exists") from exc
    except OSError as exc:
        raise GuestQualificationError("could not create private per-run evidence directory") from exc

    receipt = {
        "runner": RUNNER_ID,
        "run_id": None,
        "pr": None,
        "pr_head_sha": None,
        "base_sha": None,
        "tested_commit": None,
        "tested_tree": None,
        "docker_endpoint": None,
        "docker_engine_id": None,
        "commands": [["bash", "scripts/preflight.sh"], ["bash", "scripts/test.sh"]],
        "preflight_exit_code": None,
        "started_at": clock(),
        "status": "preflight_failed",
        "exit_code": None,
    }
    receipt_path = evidence_dir / "full-test-result.json"
    try:
        repo = repo.resolve(strict=True)
        if evidence_dir.resolve(strict=True).is_relative_to(repo):
            raise GuestQualificationError("private evidence directory must be outside the source checkout")
        attestation_name = environ.get("PROJECTFLOW_LOCAL_CI_ATTESTATION_FILE", "")
        if not attestation_name or not Path(attestation_name).is_absolute():
            raise GuestQualificationError("trusted runner attestation file is required")
        attestation_path = Path(attestation_name)
        value = _read_private_attestation(attestation_path, uid=current_uid)
        attestation = _validate_attestation(value, environ)
        source = _verify_checkout(repo, attestation, runner=runner)
        docker_env, owner = _create_owner_manifest(
            attestation_path, attestation, environ, runner=runner,
            owner_loader=owner_loader, docker_lookup=docker_lookup, uid=current_uid,
        )
        receipt.update(source)
        receipt.update({"run_id": owner.run_id, "docker_endpoint": owner.endpoint,
                        "docker_engine_id": owner.engine_id})
        junit_path = evidence_dir / "full-suite.xml"
        log_path = evidence_dir / "full-suite.log"
        preflight_log_path = evidence_dir / "preflight.log"
        test_env = dict(docker_env)
        # The B09 application CLI uses DOCKER_HOST from the verified runner.
        # Do not let a inherited named context or TLS override redirect it.
        for key in ("DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"):
            test_env.pop(key, None)
        test_env["PYTEST_ADDOPTS"] = f"--junitxml={junit_path}"
        def execute(args, *, cwd, env, log, timeout):
            with log.open("x", encoding="utf-8") as stream:
                completed = subprocess.run(args, cwd=cwd, env=env, stdout=stream,
                                           stderr=subprocess.STDOUT, timeout=timeout, check=False)
            return completed.returncode
        preflight_runner = preflight_runner or execute
        receipt["phase"] = "preflight"
        preflight_exit = preflight_runner(["bash", "scripts/preflight.sh"], cwd=repo,
                                          env=test_env, log=preflight_log_path, timeout=PREFLIGHT_TIMEOUT)
        receipt["preflight_exit_code"] = int(preflight_exit)
        receipt["preflight_log_sha256"] = _file_sha256(preflight_log_path)
        if preflight_exit != 0:
            receipt.update({"status": "failed", "exit_code": int(preflight_exit),
                            "failure": "repository preflight failed", "finished_at": clock()})
            _write_receipt(receipt_path, receipt)
            return int(preflight_exit), receipt_path
        suite_runner = suite_runner or execute
        receipt["phase"] = "full_test"
        exit_code = suite_runner(["bash", "scripts/test.sh"], cwd=repo, env=test_env,
                                 log=log_path, timeout=FULL_TEST_TIMEOUT)
        receipt["exit_code"] = int(exit_code)
        receipt["test_exit_code"] = int(exit_code)
        receipt["test_log_sha256"] = _file_sha256(log_path)
        if not junit_path.is_file():
            receipt["status"] = "failed"
            raise GuestQualificationError("full test suite produced no JUnit artifact")
        receipt["junit_sha256"] = hashlib.sha256(junit_path.read_bytes()).hexdigest()
        receipt["status"] = "failed"
        receipt["junit"] = _junit_counts(junit_path)
        if exit_code != 0 or any(receipt["junit"][key] for key in ("failures", "errors", "skipped")):
            receipt["status"] = "failed"
            if exit_code == 0:
                receipt["exit_code"] = 1
            receipt["finished_at"] = clock()
            _write_receipt(receipt_path, receipt)
            return receipt["exit_code"], receipt_path
        receipt["status"] = "passed"
        receipt["finished_at"] = clock()
        _write_receipt(receipt_path, receipt)
        return 0, receipt_path
    except GuestQualificationError as exc:
        receipt["failure"] = str(exc)
        receipt["finished_at"] = clock()
        _write_receipt(receipt_path, receipt)
        return 2, receipt_path
    except subprocess.TimeoutExpired:
        receipt.update({"status": "timeout", "exit_code": 124,
                       "failure": f"{receipt.get('phase', 'guest preflight')} exceeded its bounded guest timeout",
                       "finished_at": clock()})
        _write_receipt(receipt_path, receipt)
        return 124, receipt_path
    except Exception as exc:
        receipt.update({"status": "failed", "failure": f"guest execution failed: {type(exc).__name__}",
                        "finished_at": clock()})
        _write_receipt(receipt_path, receipt)
        return 1, receipt_path


def main() -> int:
    os.umask(0o077)
    repo = Path(os.environ.get("PROJECTFLOW_LOCAL_CI_REPO", "/work/repo"))
    evidence_root = Path(os.environ.get("PROJECTFLOW_LOCAL_CI_EVIDENCE_ROOT", "/work/evidence/b09-full"))
    try:
        result, receipt = run_full_suite(repo, evidence_root, dict(os.environ))
    except GuestQualificationError as exc:
        print(f"B09_FULL_SUITE status=FAIL exit=2 receipt=unavailable reason={exc}")
        return 2
    print(f"B09_FULL_SUITE status={'PASS' if result == 0 else 'FAIL'} exit={result} receipt={receipt}")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
