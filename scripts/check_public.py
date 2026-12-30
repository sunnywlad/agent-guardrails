#!/usr/bin/env python3
"""Refuse publication if the repository leaks personal data or does not install.

Scans the files that would be committed and the whole Git history, since a push
ships both. Personal terms are never written here: they come from this machine
($HOME, $USER, git config, the gh login) and from the ignored .check_public.local.
"""
import argparse
import getpass
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

HOME_PATH = re.compile(r"(?:/home/|/Users/|[A-Za-z]:\\Users\\)[A-Za-z0-9._-]+")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
ALLOWED_EMAIL = re.compile(r"@(?:[A-Za-z0-9-]+\.)*(?:invalid|example|example\.(?:com|org|net)|users\.noreply\.github\.com)$")
# Account names that are ordinary words would flag half of any code base.
GENERIC_USERS = {"root", "user", "runner", "admin", "ubuntu"}


def output(*command):
    try:
        result = subprocess.run(command, capture_output=True, text=True, errors="replace")
    except OSError:
        return ""
    return result.stdout if result.returncode == 0 else ""


def personal_terms(root):
    home = os.environ.get("HOME", "")
    terms = {home, getpass.getuser()}
    for key in ("user.email", "github.user"):
        for value in output("git", "-C", str(root), "config", "--get-all", key).split():
            if not ALLOWED_EMAIL.search(value):
                terms |= {value, value.split("@")[0]}
    hosts = Path(home) / ".config" / "gh" / "hosts.yml"
    if hosts.is_file():
        # Only the login names: this file may also hold tokens.
        terms |= set(re.findall(r"^\s*user:\s*(\S+)", hosts.read_text(errors="replace"), re.M))
    local = root / ".check_public.local"
    if local.is_file():
        terms |= {line.strip() for line in local.read_text().splitlines()}
    return [re.compile(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])", re.I)
            for term in sorted(terms) if len(term) >= 3 and term.lower() not in GENERIC_USERS]


def public_repository(root):
    """The address declared in pyproject.toml: it names the account on purpose."""
    project = root / "pyproject.toml"
    if not project.is_file():
        return None
    return tomllib.loads(project.read_text())["project"].get("urls", {}).get("Repository")


def without_public_identity(line, repository):
    line = EMAIL.sub(lambda match: "" if ALLOWED_EMAIL.search(match.group()) else match.group(), line)
    return re.sub(re.escape(repository) + r"(?![A-Za-z0-9_-])", "", line) if repository else line


def scan(label, text, terms, allowed_line, repository=None):
    findings = []
    for number, line in enumerate(text.splitlines(), 1):
        if allowed_line and line.lstrip("+- ") == allowed_line:
            continue
        kinds = []
        if HOME_PATH.search(line):
            kinds.append("personal path")
        if any(not ALLOWED_EMAIL.search(address) for address in EMAIL.findall(line)):
            kinds.append("email address")
        if any(term.search(without_public_identity(line, repository)) for term in terms):
            kinds.append("user or account name")
        findings += [f"{label}:{number}: {kind}" for kind in kinds]
    return findings


def check_content(root):
    listed = subprocess.run(["git", "-C", str(root), "ls-files", "-co", "--exclude-standard", "-z"],
                            capture_output=True, text=True, check=True).stdout
    terms = personal_terms(root)
    repository = public_repository(root)
    license_file = root / "LICENSE"
    license_text = license_file.read_text() if license_file.is_file() else ""
    holder = re.search(r"^Copyright \(c\) .+$", license_text, re.M)
    findings = []
    if "MIT License" not in license_text or not holder:
        findings.append("LICENSE: missing, or no MIT title and copyright line")
    allowed_line = holder.group(0) if holder else None
    for name in filter(None, listed.split("\0")):
        path = root / name
        findings += scan(name, name, terms, None)
        if path.is_symlink():
            findings += scan(name, os.readlink(path), terms, None)
        elif path.is_file():
            findings += scan(name, path.read_text(errors="replace"), terms, allowed_line, repository)
    # Author names are meant to be public; addresses, messages and past contents are checked.
    history = output("git", "-C", str(root), "log", "--all", "-p", "--no-color", "--no-ext-diff",
                     "--no-textconv", "--format=commit %h%n%ae%n%ce%n%B")
    findings += scan("git history", history, terms, allowed_line, repository)
    return findings


def check_secrets(root):
    if not shutil.which("gitleaks"):
        print("warning: gitleaks not found, secrets were NOT checked", file=sys.stderr)
        return []
    findings = []
    for mode in ("git", "dir"):
        result = subprocess.run(["gitleaks", mode, str(root), "--no-banner", "--redact"],
                                capture_output=True, text=True)
        if result.returncode:
            findings.append(f"gitleaks {mode} failed:\n{result.stderr.strip()}")
    return findings


def check_install(root):
    if not shutil.which("uv"):
        return ["uv not found: cannot verify that the commands start once installed"]
    with (root / "pyproject.toml").open("rb") as stream:
        commands = tomllib.load(stream)["project"]["scripts"]
    with tempfile.TemporaryDirectory() as temp:
        env = {**os.environ, "UV_TOOL_DIR": f"{temp}/tools", "UV_TOOL_BIN_DIR": f"{temp}/bin",
               "UV_CACHE_DIR": f"{temp}/cache"}
        installed = subprocess.run(["uv", "tool", "install", str(root)], env=env, capture_output=True, text=True)
        if installed.returncode:
            return [f"installation failed:\n{installed.stderr.strip()}"]
        findings = []
        for name in commands:
            try:
                started = subprocess.run([f"{temp}/bin/{name}", "--help"], cwd=temp, capture_output=True, timeout=30)
                if started.returncode:
                    findings.append(f"{name} --help exited with {started.returncode}")
            except (OSError, subprocess.TimeoutExpired) as exc:
                findings.append(f"{name} does not start: {exc}")
        return findings


def main(argv=None):
    parser = argparse.ArgumentParser(prog="check_public.py", description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=Path(__file__).resolve().parents[1], help="repository to check")
    parser.add_argument("--skip-install", action="store_true", help="only check contents and secrets")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    findings = check_content(root) + check_secrets(root)
    if not args.skip_install:
        findings += check_install(root)
    if findings:
        print("\n".join(findings))
        print(f"NOT publishable: {len(findings)} finding(s)")
        return 1
    print("publishable: no finding")
    return 0


if __name__ == "__main__":
    sys.exit(main())
