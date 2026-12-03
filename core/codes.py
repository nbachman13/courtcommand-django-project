"""Access codes like INT-MX-4K7Q (division) and WATCH-7K2Q (spectator)."""
import secrets

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I
TYPE_ABBR = {"MENS": "MN", "WOMENS": "WM", "MIXED": "MX", "SCRAMBLE": "SC"}


def random_chars(n: int) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(n))


def level_prefix(level_name: str) -> str:
    letters = "".join(c for c in level_name.upper() if c.isalpha())
    return (letters[:3] or "LVL").ljust(3, "X")


def make_division_code(level_name: str, division_type: str) -> str:
    return f"{level_prefix(level_name)}-{TYPE_ABBR.get(division_type, 'DV')}-{random_chars(4)}"


def make_spectator_code() -> str:
    return f"WATCH-{random_chars(4)}"


def normalize_code(code: str) -> str:
    return "".join((code or "").upper().split())
