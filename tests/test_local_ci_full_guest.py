"""Mock-only tests for the installed runner's future full-suite guest contract."""
from __future__ import annotations

import json
from itertools import cycle
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

from test_support.docker_test_safety import load_verified_docker_test_owner
from test_support.local_ci_full_guest import run_full_suite


RUN_ID = "pf-ci-0123456789abcdef"
HEAD = "a" * 40
BASE = "b" * 40
COMMIT = "c" * 40
TREE = "d" * 40
ENGINE = "engine-test-0001"
REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_runner_attestation(root: Path, *, run_id=RUN_ID, endpoint=None) -> tuple[Path, dict]:
    root.mkdir(mode=0o700)
    endpoint = endpoint or f"unix://{root / 'docker.sock'}"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(endpoint[len("unix://"):])
    os.chmod(endpoint[len("unix://"):], 0o600)
    sock.close()
    value = {
        "schema_version": 1,
        "runner": "projectflow-local-ci",
        "run_id": run_id,
        "container": run_id,
        "container_label": "owned",
        "pr": 107,
        "head_sha": HEAD,
        "base_sha": BASE,
        "tested_commit": COMMIT,
        "tested_tree": TREE,
        "docker_endpoint": endpoint,
    }
    path = root / "runner-attestation.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    os.chmod(path, 0o400)
    return path, value


class FullGuestContractTests(unittest.TestCase):
    def _env(self, attestation: Path, *, run_id=RUN_ID) -> dict[str, str]:
        endpoint = f"unix://{attestation.parent / 'docker.sock'}"
        return {
            "PROJECTFLOW_LOCAL_CI_RUN_ID": run_id,
            "PROJECTFLOW_LOCAL_CI_ATTESTATION_FILE": str(attestation),
            "PROJECTFLOW_TEST_DOCKER_BIN": "/usr/bin/docker",
            "DOCKER_HOST": endpoint,
            "DOCKER_CONTEXT": "foreign-context",
            "DOCKER_TLS_VERIFY": "1",
            "DOCKER_CERT_PATH": "/synthetic/certs",
        }

    @staticmethod
    def _git_and_docker_runner(*, engine_ids=None):
        sequence = cycle(engine_ids or [ENGINE])

        def run(args, **kwargs):
            if args[0] == "git":
                output = {
                    ("rev-parse", "HEAD"): COMMIT,
                    ("rev-parse", "HEAD^{tree}"): TREE,
                    ("status", "--porcelain", "--untracked-files=all"): "",
                }[tuple(args[1:])]
                return subprocess.CompletedProcess(args, 0, stdout=output + "\n", stderr="")
            if "info" in args:
                return subprocess.CompletedProcess(args, 0, stdout=next(sequence) + "\n", stderr="")
            raise AssertionError(f"unexpected subprocess command: {args!r}")

        return run

    @staticmethod
    def _suite_pass(args, *, cwd, env, log, timeout):
        assert args == ["bash", "scripts/test.sh"]
        assert timeout == 50 * 60
        assert "DOCKER_CONTEXT" not in env
        assert "DOCKER_TLS_VERIFY" not in env
        assert "DOCKER_CERT_PATH" not in env
        log.write_text("mocked full-suite child output\n", encoding="utf-8")
        junit_path = Path(env["PYTEST_ADDOPTS"].split("=", 1)[1])
        suite = ET.Element("testsuite", tests="1", failures="0", errors="0", skipped="0")
        ET.SubElement(suite, "testcase", classname="fixture", name="one")
        ET.ElementTree(suite).write(junit_path, encoding="utf-8", xml_declaration=True)
        return 0

    @staticmethod
    def _preflight_pass(args, *, cwd, env, log, timeout):
        assert args == ["bash", "scripts/preflight.sh"]
        assert timeout == 5 * 60
        assert "DOCKER_CONTEXT" not in env
        log.write_text("mocked preflight child output\n", encoding="utf-8")
        return 0

    def test_missing_runner_attestation_refuses_suite_before_daemon_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            evidence = base / "evidence"
            calls = []
            status, receipt_path = run_full_suite(
                REPO_ROOT, evidence, {}, runner=lambda *a, **k: calls.append(a),
                suite_runner=lambda *a, **k: self.fail("suite must not execute without attestation"),
            )
            receipt = json.loads(receipt_path.read_text())
        self.assertEqual(2, status)
        self.assertEqual([], calls)
        self.assertEqual("preflight_failed", receipt["status"])
        self.assertIn("trusted runner attestation", receipt["failure"])

    def test_mismatched_run_identity_refuses_suite_before_daemon_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            attestation, _ = _make_runner_attestation(base / "private-run")
            env = self._env(attestation, run_id="pf-ci-fedcba9876543210")
            calls = []
            status, receipt_path = run_full_suite(
                REPO_ROOT, base / "evidence", env, runner=lambda *a, **k: calls.append(a),
                suite_runner=lambda *a, **k: self.fail("suite must not execute on identity mismatch"),
            )
            receipt = json.loads(receipt_path.read_text())
        self.assertEqual(2, status)
        self.assertEqual([], calls)
        self.assertIn("run ID does not match", receipt["failure"])

    def test_actual_daemon_engine_mismatch_refuses_suite(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            attestation, _ = _make_runner_attestation(base / "private-run")
            env = self._env(attestation)
            run = self._git_and_docker_runner(engine_ids=[ENGINE, "different-engine"])
            suite_calls = []
            status, receipt_path = run_full_suite(
                REPO_ROOT, base / "evidence", env, runner=run,
                docker_lookup=lambda _name: "/usr/bin/docker",
                suite_runner=lambda *a, **k: suite_calls.append(a),
            )
            receipt = json.loads(receipt_path.read_text())
        self.assertEqual(2, status)
        self.assertEqual([], suite_calls)
        self.assertIn("owner verification rejected", receipt["failure"])

    def test_unavailable_actual_daemon_never_creates_owner_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            attestation, _ = _make_runner_attestation(base / "private-run")
            env = self._env(attestation)

            def daemon_unavailable(args, **kwargs):
                if args[0] == "git":
                    return self._git_and_docker_runner()(args, **kwargs)
                return subprocess.CompletedProcess(args, 1, stdout="", stderr="unavailable")

            status, receipt_path = run_full_suite(
                REPO_ROOT, base / "evidence", env, runner=daemon_unavailable,
                docker_lookup=lambda _name: "/usr/bin/docker",
                suite_runner=lambda *a, **k: self.fail("suite must not execute without daemon identity"),
            )
            receipt = json.loads(receipt_path.read_text())
            owner_manifest = attestation.parent / "docker-owner.json"
        self.assertEqual(2, status)
        self.assertFalse(owner_manifest.exists())
        self.assertEqual("preflight_failed", receipt["status"])
        self.assertIn("returned no engine identity", receipt["failure"])

    def test_wrong_exact_source_refuses_daemon_probe_and_suite(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            attestation, _ = _make_runner_attestation(base / "private-run")
            env = self._env(attestation)

            def wrong_checkout(args, **kwargs):
                if args[0] == "git" and tuple(args[1:]) == ("rev-parse", "HEAD"):
                    return subprocess.CompletedProcess(args, 0, stdout="e" * 40 + "\n", stderr="")
                raise AssertionError("no later source or Docker probe should run")

            status, receipt_path = run_full_suite(
                REPO_ROOT, base / "evidence", env, runner=wrong_checkout,
                suite_runner=lambda *a, **k: self.fail("suite must not execute for wrong source"),
            )
            receipt = json.loads(receipt_path.read_text())
        self.assertEqual(2, status)
        self.assertIn("exact source", receipt["failure"])

    def test_exact_source_receipt_only_passes_after_verified_owner_and_junit(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            attestation, _ = _make_runner_attestation(base / "private-run")
            env = self._env(attestation)
            runner = self._git_and_docker_runner()
            suite_calls = []

            def suite(args, **kwargs):
                suite_calls.append(args)
                return self._suite_pass(args, **kwargs)

            status, receipt_path = run_full_suite(
                REPO_ROOT, base / "evidence", env, runner=runner,
                docker_lookup=lambda _name: "/usr/bin/docker",
                owner_loader=lambda values: load_verified_docker_test_owner(
                    values, runner=runner, docker_bin="/usr/bin/docker", uid=os.getuid(),
                ),
                preflight_runner=self._preflight_pass,
                suite_runner=suite,
            )
            receipt = json.loads(receipt_path.read_text())
        self.assertEqual(0, status)
        self.assertEqual([["bash", "scripts/test.sh"]], suite_calls)
        self.assertEqual({"pr": 107, "pr_head_sha": HEAD, "base_sha": BASE,
                          "tested_commit": COMMIT, "tested_tree": TREE},
                         {k: receipt[k] for k in ("pr", "pr_head_sha", "base_sha", "tested_commit", "tested_tree")})
        self.assertEqual(RUN_ID, receipt["run_id"])
        self.assertEqual(ENGINE, receipt["docker_engine_id"])
        self.assertEqual({"tests": 1, "failures": 0, "errors": 0, "skipped": 0}, receipt["junit"])
        self.assertEqual("passed", receipt["status"])
        self.assertTrue(receipt["junit_sha256"])

    def test_nonzero_suite_exit_is_preserved_even_with_clean_junit(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            attestation, _ = _make_runner_attestation(base / "private-run")
            env = self._env(attestation)

            def failed_suite(args, *, cwd, env, log, timeout):
                log.write_text("synthetic failing child\n", encoding="utf-8")
                junit_path = Path(env["PYTEST_ADDOPTS"].split("=", 1)[1])
                suite = ET.Element("testsuite", tests="1", failures="0", errors="0", skipped="0")
                ET.SubElement(suite, "testcase", classname="fixture", name="one")
                ET.ElementTree(suite).write(junit_path, encoding="utf-8", xml_declaration=True)
                return 7

            status, receipt_path = run_full_suite(
                REPO_ROOT, base / "evidence", env, runner=self._git_and_docker_runner(),
                docker_lookup=lambda _name: "/usr/bin/docker",
                owner_loader=lambda values: load_verified_docker_test_owner(
                    values, runner=self._git_and_docker_runner(), docker_bin="/usr/bin/docker", uid=os.getuid(),
                ),
                preflight_runner=self._preflight_pass,
                suite_runner=failed_suite,
            )
            receipt = json.loads(receipt_path.read_text())
        self.assertEqual(7, status)
        self.assertEqual(7, receipt["exit_code"])
        self.assertEqual("failed", receipt["status"])

    def test_zero_exit_with_skipped_junit_is_not_reported_as_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            attestation, _ = _make_runner_attestation(base / "private-run")
            env = self._env(attestation)

            def skipped_suite(args, *, cwd, env, log, timeout):
                log.write_text("mocked skipped suite\n", encoding="utf-8")
                junit_path = Path(env["PYTEST_ADDOPTS"].split("=", 1)[1])
                suite = ET.Element("testsuite", tests="1", failures="0", errors="0", skipped="1")
                testcase = ET.SubElement(suite, "testcase", classname="fixture", name="one")
                ET.SubElement(testcase, "skipped", message="fixture")
                ET.ElementTree(suite).write(junit_path, encoding="utf-8", xml_declaration=True)
                return 0

            status, receipt_path = run_full_suite(
                REPO_ROOT, base / "evidence", env, runner=self._git_and_docker_runner(),
                docker_lookup=lambda _name: "/usr/bin/docker",
                preflight_runner=self._preflight_pass,
                suite_runner=skipped_suite,
            )
            receipt = json.loads(receipt_path.read_text())
        self.assertEqual(1, status)
        self.assertEqual(1, receipt["exit_code"])
        self.assertEqual("failed", receipt["status"])
        self.assertEqual(1, receipt["junit"]["skipped"])


if __name__ == "__main__":
    unittest.main()
