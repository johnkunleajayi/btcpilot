import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import config


class EnvironmentTests(TestCase):
    def test_env_file_is_anchored_to_backend(self):
        self.assertEqual(config.ENV_FILE, Path(__file__).resolve().parents[1] / ".env")

    def test_file_defaults_and_process_precedence(self):
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
            fixture = Path(directory) / ".env"
            fixture.write_text("DATABASE_URL=file-default\nCRON_SECRET=file-default\n", encoding="utf-8")
            with patch.object(config, "ENV_FILE", fixture), patch.dict(os.environ, {}, clear=True):
                self.assertEqual(config.load_config()["DATABASE_URL"], "file-default")
                self.assertNotIn("DATABASE_URL", os.environ)
                with patch.dict(os.environ, {"DATABASE_URL": "process-value", "CRON_SECRET": ""}):
                    self.assertEqual(config.load_config()["DATABASE_URL"], "process-value")
                    self.assertEqual(config.load_config()["CRON_SECRET"], "")
