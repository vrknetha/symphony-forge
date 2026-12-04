"""Check the Git requirement before commands use the checkout."""
import re

from forge import repo


def require_supported_git() -> None:
    version = repo.git("--version").removeprefix("git version ")
    match = re.match(r"(\d+)\.(\d+)", version)
    if match and tuple(map(int, match.groups())) < (2, 38):
        raise repo.Refused(
            f"Found Git {version}. Forge needs Git 2.38 or newer. Install a newer Git on this runner. "
            "On Ubuntu, run sudo add-apt-repository -y ppa:git-core/ppa, "
            "then sudo apt-get update and sudo apt-get install -y git.", "")
