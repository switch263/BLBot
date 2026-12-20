import os
import subprocess
import time

dbtype = 'sqlite'
DATA_DIR = os.environ.get('BOT_DATA_DIR', os.path.join(os.path.dirname(__file__), 'data'))
os.makedirs(DATA_DIR, exist_ok=True)
dbfile = os.path.join(DATA_DIR, 'quotes.db')

# The bot reckons "now" / "calendar day" in local time, controlled by the
# standard POSIX `TZ` env var (e.g. TZ=America/New_York; defaults to the host's
# zone, ultimately UTC in most containers). This governs once-per-day gates
# (jail cards) and day-long effects (heist shields). datetime.now() already
# reads TZ; tzset() makes the C library pick up a TZ set programmatically too
# (absent on Windows — guarded). economy.now_local()/today_str() are the read
# points.
if hasattr(time, "tzset"):
    time.tzset()

# When this process started, for !uptime. Lives here rather than in a cog
# because config is imported once per process — a cog reload would reset it.
BOOT_TIME = time.time()

# Source repo, for linking !version to the commit it reports.
REPO_URL = "https://github.com/switch263/BLBot"


def _read_commit_sha(env=None, root=None) -> str:
    """The commit this process is running, or "unknown".

    The image has no .git (see .dockerignore), so a deployed bot can only know
    its commit if the build baked it in: the Dockerfile turns the COMMIT_SHA
    build arg into an env var. Outside a container (a dev run from a checkout)
    there is no such variable, so ask git instead."""
    env = os.environ if env is None else env
    sha = (env.get("COMMIT_SHA") or "").strip()
    if sha and sha != "unknown":
        return sha
    root = os.path.dirname(os.path.abspath(__file__)) if root is None else root
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, timeout=5,
                             capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    sha = out.stdout.strip()
    return sha if out.returncode == 0 and sha else "unknown"


def _read_build_time(root=None) -> int | None:
    """Unix time the image was built (the Dockerfile writes .build_time), or
    None for a run that didn't come from an image build."""
    root = os.path.dirname(os.path.abspath(__file__)) if root is None else root
    try:
        with open(os.path.join(root, ".build_time")) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


# Read once at import, like BOOT_TIME: the code a process runs never changes
# underneath it (deploys are container rebuilds).
COMMIT_SHA = _read_commit_sha()
BUILD_TIME = _read_build_time()

# Discord channel where admin commands are accepted, and where kev2tall's
# smite scatters the coins seized from anyone who bounties the memorial.
ADMIN_CHANNEL_ID = 401391297211924480
