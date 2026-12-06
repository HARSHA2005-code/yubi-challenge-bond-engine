import json
import os
import subprocess
import sys
import unittest
from pathlib import Path


class TestCliEndToEnd(unittest.TestCase):
    def test_cli_run_json_outputs_valid_report(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        env = dict(os.environ)
        env["PYTHONPATH"] = str(repo_root / "src")
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "bond_engine",
                "run",
                "--json",
                "--bench-count",
                "200",
                "--workers",
                "2",
            ],
            cwd=str(repo_root),
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        payload = json.loads(proc.stdout)
        self.assertLess(payload["curve_calibration_max_error"], 1e-11)
        self.assertEqual(len(payload["priced_bonds"]), 6)
        self.assertTrue(payload["benchmark"]["deterministic_sha256_match"])


if __name__ == "__main__":
    unittest.main()
