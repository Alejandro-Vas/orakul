import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WATCHDOG = ROOT / "inference" / "watchdog.sh"
UNIT = ROOT / "inference" / "orakul-watchdog.service"


class TestWatchdogSyntax(unittest.TestCase):
    def test_bash_syntax(self):
        result = subprocess.run(
            ["bash", "-n", str(WATCHDOG)], capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class TestLlmSwapGuard(unittest.TestCase):
    def test_guard_reads_swap_and_restarts(self):
        text = WATCHDOG.read_text()
        self.assertIn("VmSwap", text)
        self.assertIn("ORAKUL_LLM_SWAP_MB", text)
        self.assertIn("ORAKUL_GUARD_COOLDOWN_MIN", text)
        self.assertIn("systemctl restart orakul-llm", text)

    def test_guard_called_after_service_checks(self):
        text = WATCHDOG.read_text()
        self.assertLess(text.index("check_service orakul-bot"), text.index("\ncheck_llm_swap\n"))

    def test_unit_writes_to_logs(self):
        text = UNIT.read_text()
        self.assertIn("ReadWritePaths=/opt/orakul/logs", text)


if __name__ == "__main__":
    unittest.main()