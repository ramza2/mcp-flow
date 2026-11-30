"""Offline deploy guard tests; fake Docker only, no daemon or network."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "deploy.sh"


class DeployGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "scripts").mkdir()
        self.script = self.root / "scripts" / "deploy.sh"
        shutil.copyfile(SCRIPT, self.script)
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "docker.log"
        fake = self.bin / "docker"
        fake.write_text("""#!/bin/bash
printf '%s\\n' "$*" >> "$MOCK_LOG"
case "$1" in
  ps) printf '%s' "$MOCK_IDS"; exit "$MOCK_PS_RC" ;;
  inspect) printf '%s' "$MOCK_CONFIG"; exit "$MOCK_INSPECT_RC" ;;
  compose) exit 0 ;;
  *) exit 99 ;;
esac
""")
        fake.chmod(0o700)
        self.env = dict(os.environ, HOME=str(self.home),
                        PATH=str(self.bin) + ":" + os.environ["PATH"],
                        MOCK_LOG=str(self.log), MOCK_IDS="", MOCK_PS_RC="0",
                        MOCK_CONFIG="", MOCK_INSPECT_RC="0")

    def run_script(self, *args):
        return subprocess.run(["bash", str(self.script), *args],
                              env=self.env, input="", text=True,
                              capture_output=True, timeout=5)

    def assert_blocked(self, *args):
        result = self.run_script(*args)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ERROR:", result.stderr)
        self.assertFalse((self.root / ".env.server").exists())
        self.assertFalse((self.root / "infra").exists())
        if self.log.exists():
            self.assertNotIn("compose", "\n".join(
                line for line in self.log.read_text().splitlines()
                if line.startswith("compose ")))

    def test_manual_directory_blocks_all_mutating_commands(self):
        (self.home / ".local/share/mcpflow/deploy").mkdir(parents=True)
        for args in [(), ("deploy",), ("--reconfigure",),
                     ("--restart",), ("--down",)]:
            with self.subTest(args=args):
                self.assert_blocked(*args)
        self.assertFalse(self.log.exists())

    def test_nonstandard_lineage_blocks(self):
        self.env.update(MOCK_IDS="cid1\n", MOCK_CONFIG=
                        f"{self.root}/compose.yaml,{self.root}/compose.server.yaml,/tmp/pin.yaml")
        self.assert_blocked("--reconfigure")

    def test_missing_lineage_blocks(self):
        self.env.update(MOCK_IDS="cid1\n")
        self.assert_blocked("--down")

    def test_docker_list_failure_blocks(self):
        self.env["MOCK_PS_RC"] = "1"
        self.assert_blocked("deploy")

    def test_inspect_failure_blocks(self):
        self.env.update(MOCK_IDS="cid1\n", MOCK_INSPECT_RC="1")
        self.assert_blocked("--restart")

    def test_normal_lineage_reaches_existing_env_validation(self):
        self.env.update(MOCK_IDS="cid1\n", MOCK_CONFIG=
                        f"{self.root}/compose.yaml,{self.root}/compose.server.yaml")
        result = self.run_script("--restart")
        self.assertIn(".env.server does not exist", result.stderr)
        self.assertIn("inspect", self.log.read_text())

    def test_empty_project_reaches_existing_env_validation(self):
        result = self.run_script("--restart")
        self.assertIn(".env.server does not exist", result.stderr)

    def test_status_and_help_available_with_manual_pins(self):
        (self.home / ".local/share/mcpflow/deploy").mkdir(parents=True)
        (self.root / ".env.server").write_text("# test\n")
        self.assertEqual(self.run_script("--help").returncode, 0)
        self.assertEqual(self.run_script("--status").returncode, 0)
        self.assertEqual(self.run_script("--logs").returncode, 0)
        self.assertNotIn("ps -aq", self.log.read_text())


if __name__ == "__main__":
    unittest.main()
