#!/usr/bin/env python3
"""Explicit MCPFlow host backup; no deploy, restore or service restart."""
from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home()
BACKUPS = HOME / "mcpflow-ops-backups" / "auto"
KEY = HOME / ".config/mcpflow/backup.key"
PINS = HOME / ".local/share/mcpflow/deploy"
KST = ZoneInfo("Asia/Seoul")
NAME = re.compile(r"auto-(\d{8}T\d{12})KST\Z")
ARCHIVE = "backup.tar.enc"
ITERATIONS = "200000"
PG = "mcpflow-postgres-1"
MINIO = "mcpflow-object-storage-1"
SECRETS = ("postgres_admin_password", "postgres_migration_password",
           "postgres_app_password", "minio_root_user", "minio_root_password",
           "secret_master_key")
PG_AUTH = 'export PGPASSWORD="$(cat /run/secrets/postgres_admin_password)"; exec "$@"'
MIRROR = r'''set -eu
umask 077
d="$1"
mkdir "$d/objects"
mc --config-dir "$d/config" alias set backup http://127.0.0.1:9000 \
  "$(cat /run/secrets/minio_root_user)" "$(cat /run/secrets/minio_root_password)" >/dev/null
mc --config-dir "$d/config" mirror backup/mcpflow-factory "$d/objects" >/dev/null
'''
MIRROR_TEMP = re.compile(r"/tmp/mcpflow-backup\.[a-zA-Z0-9]{6}\Z")


def run(args, *, output=None, input_file=None, timeout=600):
    # Never emit command stdout/stderr on failure: it may contain secrets.
    with (output.open("wb") if output else tempfile.TemporaryFile()) as out:
        if input_file:
            with input_file.open("rb") as inp:
                subprocess.run(args, stdin=inp, stdout=out, stderr=subprocess.DEVNULL,
                               check=True, timeout=timeout)
        else:
            subprocess.run(args, stdin=subprocess.DEVNULL, stdout=out,
                           stderr=subprocess.DEVNULL, check=True, timeout=timeout)
        if output is None:
            out.seek(0)
            return out.read().decode("utf-8").strip()
    return None


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def private_dir(path):
    if path.is_symlink():
        raise RuntimeError("symlink directory")
    path.mkdir(mode=0o700, exist_ok=True)
    s = path.stat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
        raise RuntimeError("backup directory must be private and owned")


def private_key(path):
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
        raise RuntimeError("key must be a private regular file")
    raw = path.read_bytes().splitlines()
    if len(raw) != 1 or len(raw[0]) < 32:
        raise RuntimeError("backup key must be a single strong passphrase")
    if path.resolve().is_relative_to(BACKUPS.parent.resolve()) or path.resolve().is_relative_to(ROOT):
        raise RuntimeError("backup key must be outside backup and source trees")


def snapshot():
    ids = run(["docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=mcpflow"]).splitlines()
    result = {}
    for cid in ids:
        raw = run(["docker", "inspect", "--format",
                   '{{json .Name}} {{json .Id}} {{json .Image}} {{json .Config.Image}} '
                   '{{json .State.Status}} {{json (index .Config.Labels "com.docker.compose.service")}} '
                   '{{json (index .Config.Labels "com.docker.compose.project")}} '
                   '{{json (index .Config.Labels "com.docker.compose.project.config_files")}}', cid])
        decoder = json.JSONDecoder()
        values = []
        while raw:
            value, end = decoder.raw_decode(raw)
            values.append(value)
            raw = raw[end:].lstrip()
        name, identity, image, tag, state, service, project, lineage = values
        if project != "mcpflow" or name in result:
            raise RuntimeError("unexpected container lineage")
        result[name] = dict(id=identity, image=image, tag=tag, state=state,
                            service=service, compose_files=lineage)
    for name, service in ((PG, "postgres"), (MINIO, "object-storage")):
        info = result.get("/" + name, {})
        if info.get("service") != service or info.get("state") != "running":
            raise RuntimeError("required MCPFlow container absent")
    return result


def config_files():
    paths = [ROOT / ".env.server", ROOT / "compose.yaml", ROOT / "compose.server.yaml"]
    paths += [ROOT / "infra/secrets/server" / name for name in SECRETS]
    if PINS.is_symlink() or not PINS.is_dir():
        raise RuntimeError("manual deployment directory missing or unsafe")
    pins = sorted(p for p in PINS.iterdir() if p.suffix in (".yaml", ".yml"))
    if not pins:
        raise RuntimeError("manual deployment pins missing")
    paths += pins
    files = {}
    for p in paths:
        if p.is_symlink() or not p.is_file() or not p.stat().st_size:
            raise RuntimeError("required configuration missing or unsafe")
        label = ("pins/" + p.name if p.parent == PINS
                 else "source/" + str(p.relative_to(ROOT)))
        files[label] = p
    return files


def pg(cid, *args, output=None, input_file=None):
    return run(["docker", "exec", "-i", cid, "sh", "-ec", PG_AUTH, "backup",
                *args], output=output, input_file=input_file)


def mirror_objects(cid, target):
    # Docker daemon produces the tar stream; the MinIO image needs no tar binary.
    # Use a fresh private directory, and copy only objects (never mc credentials).
    directory = run(["docker", "exec", cid, "sh", "-ec",
                     "umask 077; mktemp -d /tmp/mcpflow-backup.XXXXXX"])
    if not MIRROR_TEMP.fullmatch(directory):
        raise RuntimeError("unexpected mirror staging path")
    try:
        run(["docker", "exec", cid, "sh", "-ec", MIRROR, "backup", directory],
            timeout=1800)
        run(["docker", "cp", f"{cid}:{directory}/objects", "-"],
            output=target, timeout=1800)
    finally:
        # Cleanup failure also fails the backup; never publish or prune on failure.
        run(["docker", "exec", cid, "rm", "-rf", "--", directory])


def encrypt(source, target, *, decrypt=False):
    args = ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", ITERATIONS]
    args += ["-d"] if decrypt else ["-salt"]
    run(args + ["-pass", "file:" + str(KEY), "-in", str(source), "-out", str(target)])


def verified(path):
    try:
        if path.is_symlink() or not path.is_dir() or not NAME.fullmatch(path.name):
            return False
        if path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
            return False
        if {p.name for p in path.iterdir()} != {ARCHIVE, "SHA256SUMS", "verified.ok"}:
            return False
        if any(p.is_symlink() or not p.is_file() for p in path.iterdir()):
            return False
        return ((path / "verified.ok").read_text() == "MCPFLOW_BACKUP_VERIFIED_V1\n"
                and (path / "SHA256SUMS").read_text() == f"{digest(path / ARCHIVE)}  {ARCHIVE}\n")
    except (OSError, ValueError):
        return False


def retention_candidates(paths):
    # Latest per 14 distinct dates and four additional distinct ISO weeks.
    rows = []
    for p in paths:
        if not verified(p):
            continue
        try:
            stamp = dt.datetime.strptime(NAME.fullmatch(p.name)[1], "%Y%m%dT%H%M%S%f")
        except ValueError:
            continue
        rows.append((stamp, p))
    days, weeks, remove = set(), set(), []
    for stamp, p in sorted(rows, reverse=True):
        day = stamp.date()
        week = day.isocalendar()[:2]
        if day not in days and len(days) < 14:
            days.add(day)
            continue
        if day in days:
            remove.append(p)
            continue
        if week not in weeks and len(weeks) < 4:
            weeks.add(week)
            continue
        remove.append(p)
    return remove


def collect(stage):
    phase = stage / "data"
    phase.mkdir(mode=0o700)
    before = snapshot()
    pg_id, minio_id = before["/" + PG]["id"], before["/" + MINIO]["id"]
    files = config_files()
    hashes = {label: digest(p) for label, p in files.items()}
    head = run(["git", "-C", str(ROOT), "rev-parse", "HEAD"])
    dump = phase / "database.dump"
    pg(pg_id, "pg_dump", "-h", "127.0.0.1", "-U", "postgres", "-d", "mcpflow", "-Fc", output=dump)
    pg(pg_id, "pg_dumpall", "-h", "127.0.0.1", "-U", "postgres", "--roles-only", output=phase / "roles.sql")
    listing = run(["docker", "exec", "-i", pg_id, "pg_restore", "--list"], input_file=dump)
    if "TABLE DATA" not in listing or "alembic_version" not in listing:
        raise RuntimeError("dump TOC missing expected data")
    if "CREATE ROLE" not in (phase / "roles.sql").read_text():
        raise RuntimeError("roles dump empty or invalid")
    (phase / "database.toc").write_text(listing + "\n")
    objects = phase / "objects.tar"
    mirror_objects(minio_id, objects)
    with tarfile.open(objects, "r:") as tf:
        members = tf.getmembers()
        if not members or any(
            not (m.isfile() or m.isdir()) or Path(m.name).parts[:1] != ("objects",)
            or ".." in Path(m.name).parts or Path(m.name).is_absolute()
            for m in members
        ):
            raise RuntimeError("unsafe object archive")
        count = sum(m.isfile() for m in members)
    for label, p in files.items():
        dest = phase / label
        dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copyfile(p, dest)
        if digest(dest) != hashes[label]:
            raise RuntimeError("configuration changed during copy")
    if (snapshot() != before or config_files() != files
            or any(digest(p) != hashes[label] for label, p in files.items())
            or run(["git", "-C", str(ROOT), "rev-parse", "HEAD"]) != head):
        raise RuntimeError("deployment changed during backup")
    manifest = dict(format=1, created=dt.datetime.now(KST).isoformat(),
                    git_head=head, containers=before, config_sha256=hashes,
                    bucket="mcpflow-factory", mirrored_files=count,
                    consistency="independent DB and object snapshots; no cross-store PIT guarantee",
                    image_contents_included=False)
    (phase / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    plain = stage / "backup.tar"
    with tarfile.open(plain, "w") as tf:
        tf.add(phase, arcname="mcpflow")
    encrypted = stage / ARCHIVE
    encrypt(plain, encrypted)
    check = stage / "roundtrip.tar"
    encrypt(encrypted, check, decrypt=True)
    if digest(plain) != digest(check):
        raise RuntimeError("encryption roundtrip failed")
    check.unlink()
    plain.unlink()
    shutil.rmtree(phase)
    (stage / "SHA256SUMS").write_text(f"{digest(encrypted)}  {ARCHIVE}\n")
    (stage / "verified.ok").write_text("MCPFLOW_BACKUP_VERIFIED_V1\n")


def main():
    os.umask(0o077)
    private_key(KEY)
    private_dir(BACKUPS.parent)
    private_dir(BACKUPS)
    fd = os.open(BACKUPS / ".backup.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stage = Path(tempfile.mkdtemp(prefix=".staging-", dir=BACKUPS))
        try:
            name = dt.datetime.now(KST).strftime("auto-%Y%m%dT%H%M%S%fKST")
            final = BACKUPS / name
            if final.exists():
                raise RuntimeError("backup name collision")
            collect(stage)
            stage.rename(final)
            if not verified(final):
                raise RuntimeError("published verification failed")
            for old in retention_candidates(BACKUPS.iterdir()):
                if old != final and verified(old):
                    shutil.rmtree(old)
            print("MCPFLOW_AUTO_BACKUP_PASS " + final.name, flush=True)
        finally:
            if stage.exists():
                shutil.rmtree(stage)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("MCPFLOW_AUTO_BACKUP_FAIL " + type(exc).__name__, file=sys.stderr)
        sys.exit(1)
