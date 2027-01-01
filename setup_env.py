#!/usr/bin/env python3
"""Create or rotate the local admin password and session secret.

Run this on your own computer:
  py -3 setup_env.py
  python3 setup_env.py

The new password is printed once in this terminal. The session secret is
written only to .env. Other settings already in .env are left unchanged.
Rotating the secret and the session version invalidates previous admin cookies.
"""
from __future__ import annotations

import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV_PATH = ROOT / ".env"
EXAMPLE_PATH = ROOT / ".env.example"
ROTATE_KEYS = ("ADMIN_PASSWORD", "ADMIN_SESSION_SECRET", "ADMIN_SESSION_VERSION")


def new_password() -> str:
    return secrets.token_urlsafe(18)


def new_session_secret() -> str:
    return secrets.token_hex(32)


def parse_assignments(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        found[key.strip()] = value.strip().strip('"').strip("'")
    return found


def next_version(current: str | None) -> str:
    try:
        return str(int(current or "0") + 1)
    except ValueError:
        return "1"


def rewrite_env(original: str, updates: dict[str, str]) -> str:
    seen: set[str] = set()
    lines: list[str] = []
    for raw in original.splitlines():
        stripped = raw.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in updates:
                lines.append(f"{key}={updates[key]}")
                seen.add(key)
                continue
        lines.append(raw)
    missing = [key for key in ROTATE_KEYS if key not in seen]
    if missing:
        if lines and lines[-1] != "":
            lines.append("")
        lines.append("# Credenciales locales generadas por setup_env.py. No compartas este archivo.")
        for key in missing:
            lines.append(f"{key}={updates[key]}")
    text = "\n".join(lines)
    if not text.endswith("\n"):
        text += "\n"
    return text


def rotate(root: Path | None = None) -> dict[str, str]:
    base = root or ROOT
    env_path = base / ".env"
    example_path = base / ".env.example"
    if env_path.exists():
        original = env_path.read_text(encoding="utf-8")
        created = False
    elif example_path.exists():
        original = example_path.read_text(encoding="utf-8")
        created = True
    else:
        original = ""
        created = True
    current = parse_assignments(original)
    password = new_password()
    secret = new_session_secret()
    if password == secret:
        secret = new_session_secret()
    version = next_version(current.get("ADMIN_SESSION_VERSION"))
    updated = rewrite_env(original, {
        "ADMIN_PASSWORD": password,
        "ADMIN_SESSION_SECRET": secret,
        "ADMIN_SESSION_VERSION": version,
    })
    env_path.write_text(updated, encoding="utf-8")
    try:
        env_path.chmod(0o600)
    except OSError:
        pass
    return {
        "password": password,
        "version": version,
        "created": "1" if created else "0",
        "path": str(env_path),
    }


def main() -> int:
    result = rotate()
    action = "creado" if result["created"] == "1" else "rotado"
    print(f".env {action}: {result['path']}")
    print("La contraseña nueva se muestra una sola vez en esta terminal. Guárdala ahora.")
    print(f"ADMIN_PASSWORD={result['password']}")
    print("ADMIN_SESSION_SECRET quedó escrito en .env y no se muestra aquí.")
    print(f"ADMIN_SESSION_VERSION={result['version']}")
    print("Reinicia server.py. Las sesiones de administrador anteriores dejan de valer.")
    print("No subas .env a git y no lo metas en un ZIP que vayas a compartir.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
