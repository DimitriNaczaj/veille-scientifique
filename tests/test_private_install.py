import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]


class PrivateInstallerTests(unittest.TestCase):
    def test_existing_install_updates_without_input_or_messaging(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            install = root / "install"
            install.mkdir()
            (install / ".veille-installation").touch()
            config = (ROOT / "veille-scientifique.ini.example").read_text(encoding="utf-8")
            (install / "veille-scientifique.ini").write_text(config, encoding="utf-8")
            secrets = (
                "SCIENCE_DIGEST_MAIL_PASSWORD=example\n"
                "SCIENCE_DIGEST_FEEDBACK_SECRET=feedback\n"
                "SCIENCE_DIGEST_LINKEDIN_SECRET=linkedin\n"
            )
            (install / "secrets.env").write_text(secrets, encoding="utf-8")
            state = root / "installer.env"
            state.write_text(
                f"INSTALL_ROOT={install}\nPYTHON_BIN={sys.executable}\n",
                encoding="utf-8",
            )

            # The downloaded fixture supports migration and local tests only.
            # Any attempt to contact IMAP, SMTP or run a daily digest fails.
            source = root / "archive-source"
            (source / "veille").mkdir(parents=True)
            (source / "tests").mkdir()
            (source / "tests" / "test_fixture.py").write_text(
                "import unittest\nclass Fixture(unittest.TestCase):\n"
                "    def test_ok(self): pass\n", encoding="utf-8"
            )
            (source / "scripts").mkdir()
            (source / "pyproject.toml").touch()
            (source / "veille" / "__init__.py").write_text(
                '__version__ = "test-version"\n', encoding="utf-8"
            )
            (source / "veille" / "__main__.py").write_text(
                'import sys\nassert sys.argv[1] == "migrate-secrets"\n', encoding="utf-8"
            )
            for script in (ROOT / "scripts").glob("*.sh"):
                (source / "scripts" / script.name).touch()
            archive = root / "fixture.tar.gz"
            with tarfile.open(archive, "w:gz") as stream:
                stream.add(source, arcname="fixture")
            # DSM may mount temporary directories with noexec. A Bash
            # function replaces curl without executing a temporary file.
            result = subprocess.run(
                [
                    "bash",
                    "-c",
                    """
                    curl() {
                        while [[ $# -gt 1 ]]; do
                            if [[ "$1" == "--output" ]]; then
                                cp "$FIXTURE_ARCHIVE" "$2"
                                return
                            fi
                            shift
                        done
                        return 1
                    }
                    installer=$1
                    shift
                    source "$installer"
                    """,
                    "installer-test",
                    str(ROOT / "scripts" / "install-nas.sh"),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                env={
                    **os.environ,
                    "WIZARD_STATE_FILE": str(state),
                    "FIXTURE_ARCHIVE": str(archive),
                    "LINKEDIN_PREPARATION_ROOT": str(root / "linkedin"),
                },
                timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Version installée : test-version", result.stdout)
            self.assertNotIn("Diagnostics de la boîte", result.stdout)
            self.assertNotIn("Recette quotidienne isolée", result.stdout)
            self.assertNotIn("Adresses du digest", result.stdout)
            self.assertEqual((install / "secrets.env").read_text(encoding="utf-8"), secrets)
            self.assertEqual((install / "veille-scientifique.ini").read_text(encoding="utf-8"), config)
            self.assertTrue((install / "DSM_TASK_COMMAND.txt").is_file())

    def test_installer_prepares_elsevier_key_without_embedding_it_in_config(self):
        script = (ROOT / "scripts" / "install-nas.sh").read_text(
            encoding="utf-8"
        )
        example = (ROOT / "veille-scientifique.ini.example").read_text(
            encoding="utf-8"
        )

        self.assertIn("[elsevier]", script)
        self.assertIn("api_key_env = ELSEVIER_API_KEY", script)
        self.assertIn("export ELSEVIER_API_KEY", script)
        self.assertIn("[elsevier]", example)
        self.assertIn("api_key_env = ELSEVIER_API_KEY", example)
        self.assertNotIn("api_key =", example)

    def test_installer_tries_public_archive_before_private_token_fallback(self):
        script = (ROOT / "scripts" / "install-nas.sh").read_text(encoding="utf-8")

        self.assertIn(
            'PUBLIC_REPOSITORY_ARCHIVE="https://github.com/'
            'DimitriNaczaj/veille-scientifique/archive/refs/heads/main.tar.gz"',
            script,
        )
        self.assertIn(
            'PRIVATE_REPOSITORY_ARCHIVE="https://api.github.com/repos/'
            'DimitriNaczaj/veille-scientifique/tarball/main"',
            script,
        )
        self.assertLess(
            script.index('"$PUBLIC_REPOSITORY_ARCHIVE"'),
            script.index('ask_secret GITHUB_TOKEN'),
        )
        self.assertIn('ask_secret GITHUB_TOKEN "Jeton GitHub temporaire :"', script)
        self.assertIn('Authorization: Bearer %s', script)
        self.assertIn('unset GITHUB_TOKEN', script)
        self.assertNotIn('write_env GITHUB_TOKEN', script)
        self.assertNotIn('GITHUB_TOKEN=', script.split('TOTAL_STAGES=8', 1)[1])

    def test_installer_provisions_an_independent_linkedin_secret(self):
        script = (ROOT / "scripts" / "install-nas.sh").read_text(
            encoding="utf-8"
        )
        example = (ROOT / "veille-scientifique.ini.example").read_text(
            encoding="utf-8"
        )

        self.assertIn("[linkedin]", script)
        self.assertIn("SCIENCE_DIGEST_LINKEDIN_SECRET", script)
        self.assertIn("export SCIENCE_DIGEST_LINKEDIN_SECRET", script)
        self.assertIn("[linkedin]", example)
        self.assertIn(
            "token_secret_env = SCIENCE_DIGEST_LINKEDIN_SECRET", example
        )
        self.assertIn(
            '"token_secret_env": "SCIENCE_DIGEST_LINKEDIN_SECRET"', script
        )
        self.assertIn("LINKEDIN_PREPARATION_ROOT", script)

    def test_installer_disables_linkedin_during_the_isolated_smoke_test(self):
        script = (ROOT / "scripts" / "install-nas.sh").read_text(
            encoding="utf-8"
        )
        smoke_stage = script.split('stage "Recette quotidienne isolée"', 1)[1]
        smoke_command = smoke_stage.split(
            'stage "Courriel de contrôle et prochaine étape"', 1
        )[0]

        self.assertIn("--no-feedback", smoke_command)
        self.assertIn("--no-linkedin", smoke_command)
        self.assertIn("--no-send", smoke_command)

    def test_readme_bootstrap_hides_and_clears_the_private_token(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")

        self.assertIn(
            "https://raw.githubusercontent.com/DimitriNaczaj/"
            "veille-scientifique/main/scripts/install-nas.sh",
            readme,
        )
        self.assertIn('read -rsp "Jeton GitHub : " GITHUB_TOKEN', readme)
        self.assertIn('application/vnd.github.raw+json', readme)
        self.assertIn('GITHUB_TOKEN="$GITHUB_TOKEN" bash', readme)
        self.assertIn('unset GITHUB_TOKEN', readme)


if __name__ == "__main__":
    unittest.main()
