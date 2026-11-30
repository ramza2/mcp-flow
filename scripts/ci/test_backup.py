"""Offline tests; no Docker, production data or external services."""
import importlib.util
import datetime as dt
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("backup", Path(__file__).resolve().parents[1] / "backup.py")
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def complete(self, day, hour=4):
        stamp = dt.datetime.combine(day, dt.time(hour))
        p = self.root / stamp.strftime("auto-%Y%m%dT%H%M%S%fKST")
        p.mkdir(mode=0o700)
        (p / b.ARCHIVE).write_bytes(b"encrypted fixture")
        (p / "SHA256SUMS").write_text(f"{b.digest(p / b.ARCHIVE)}  {b.ARCHIVE}\n")
        (p / "verified.ok").write_text("MCPFLOW_BACKUP_VERIFIED_V1\n")
        return p

    def test_verified_and_corruption(self):
        p = self.complete(dt.date(2026, 11, 30))
        self.assertTrue(b.verified(p))
        (p / b.ARCHIVE).write_bytes(b"corrupt")
        self.assertFalse(b.verified(p))

    def test_retention_and_manual_preservation(self):
        end = dt.date(2026, 11, 30)
        all_rows = [self.complete(end - dt.timedelta(days=i)) for i in range(70)]
        manual = self.root / "ops01b-20261130"
        manual.mkdir()
        staging = self.root / ".staging-failed"
        staging.mkdir()
        corrupt = all_rows[-1]
        (corrupt / b.ARCHIVE).write_bytes(b"corrupt")
        removed = b.retention_candidates(self.root.iterdir())
        self.assertEqual(len(removed), 69 - 18)
        self.assertTrue(all(p not in removed for p in all_rows[:14]))
        self.assertTrue(all(p not in removed for p in (manual, staging, corrupt)))

    def test_duplicate_day_keeps_newest(self):
        d = dt.date(2026, 11, 30)
        old, new = self.complete(d, 4), self.complete(d, 5)
        self.assertEqual(b.retention_candidates(self.root.iterdir()), [old])
        self.assertTrue(b.verified(new))

    def test_symlinks_never_verified(self):
        p = self.complete(dt.date(2026, 11, 30))
        link = self.root / "auto-20261129T043000000000KST"
        link.symlink_to(p, target_is_directory=True)
        self.assertFalse(b.verified(link))

    def test_key_permissions(self):
        key = self.root / "key"
        key.write_bytes(b"x" * 48)
        key.chmod(0o644)
        with self.assertRaises(RuntimeError):
            b.private_key(key)
        key.chmod(0o600)
        with patch.object(b, "ROOT", self.root / "src"), patch.object(b, "BACKUPS", self.root / "store/auto"):
            b.private_key(key)

    def test_failed_collection_never_prunes(self):
        parent = self.root / "store"
        parent.mkdir(mode=0o700)
        auto = parent / "auto"
        auto.mkdir(mode=0o700)
        key = self.root / "key"
        key.write_bytes(b"x" * 48)
        key.chmod(0o600)
        with patch.object(b, "BACKUPS", auto), patch.object(b, "KEY", key), \
             patch.object(b, "ROOT", self.root / "src"), \
             patch.object(b, "collect", side_effect=RuntimeError("fixture")), \
             patch.object(b, "retention_candidates") as prune:
            with self.assertRaises(RuntimeError):
                b.main()
            prune.assert_not_called()
        self.assertEqual([p.name for p in auto.iterdir()], [".backup.lock"])


if __name__ == "__main__":
    unittest.main()
