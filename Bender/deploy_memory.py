"""Install only user-owned files over the user's existing SSH connection."""
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main():
    base = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "OpenSSH"
    ssh = str(base / "ssh.exe") if os.name == "nt" else "ssh"
    scp = str(base / "scp.exe") if os.name == "nt" else "scp"
    options = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=yes"]
    command = """umask 077
mkdir -p .local/share/bender-memory
chmod 700 .local/share/bender-memory
python3 - <<'PY'
from pathlib import Path
from datetime import datetime, timezone
import sqlite3, shutil
root = Path('.local/share/bender-memory')
if (root / 'memory_rpc.py').exists():
    backup = root / 'backups' / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    backup.mkdir(parents=True)
    for source in root.glob('*.py'):
        shutil.copy2(source, backup / source.name)
    database = root / 'data/memory.sqlite3'
    if database.exists():
        source = sqlite3.connect(database)
        destination = sqlite3.connect(backup / 'memory.sqlite3')
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
PY
"""
    subprocess.run([ssh, *options, "greed@10.0.0.81", "sh -s"], input=command.encode(), check=True)
    subprocess.run([scp, *options, str(ROOT / "server" / "memory_store.py"), str(ROOT / "server" / "memory_rpc.py"), str(ROOT / "server" / "organizer_store.py"), str(ROOT / "server" / "agenda_store.py"),
                    "greed@10.0.0.81:.local/share/bender-memory/"], check=True)
    from bender.memory import SSHMemoryClient
    status = SSHMemoryClient().health()
    print(json.dumps({"installed": True, "persistent": status["persistent"], "count": status["count"]}))


if __name__ == "__main__":
    main()
