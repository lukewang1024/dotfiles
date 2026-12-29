import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ZSHENV = Path(__file__).resolve().parents[1] / "config/zsh/.zshenv"


@unittest.skipUnless(shutil.which("zsh"), "zsh is required")
class CodexHomeTest(unittest.TestCase):
    def test_login_spelling_and_isolated_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            physical = root / "physical"
            (physical / ".codex").mkdir(parents=True)
            login = root / "login"
            login.symlink_to(physical, target_is_directory=True)
            script = ZSHENV.read_text().replace("/home/$USERNAME", str(login))
            script += '\nprint -r -- "$HOME" "${CODEX_HOME-unset}"\n'
            for home, profile, expected in [
                (login, None, "unset"),
                (physical, login / ".codex", "unset"),
                (login, physical / ".codex", "unset"),
                (physical, root / "profile", str(root / "profile")),
                (root, root / ".codex", str(root / ".codex")),
            ]:
                with self.subTest(home=home, profile=profile):
                    env = dict(os.environ, HOME=str(home))
                    env.pop("CODEX_HOME", None)
                    if profile:
                        env["CODEX_HOME"] = str(profile)
                    result = subprocess.check_output(
                        ["zsh", "-fuc", script], env=env, text=True
                    )
                    self.assertEqual(result.strip(), f"{root if home == root else login} {expected}")
