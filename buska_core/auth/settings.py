from dataclasses import dataclass, field
from datetime import timedelta

# Most-used passwords in Brazil and worldwide, lowercase. The breach lookup covers the rest.
# Apps add their own product/region terms: DEFAULT_COMMON_PASSWORDS | {"myproduct123"}.
DEFAULT_COMMON_PASSWORDS = frozenset(
    {
        "12345678", "123456789", "1234567890", "12345678910", "11111111", "00000000",
        "87654321", "123123123", "password", "password1", "password123", "qwertyui",
        "qwerty123", "qwertyuiop", "abcd1234", "abc12345", "abcdefgh", "senha123",
        "senha1234", "senha12345", "minhasenha", "mudar123", "brasil123", "brasil2024",
        "iloveyou", "admin123", "administrador", "welcome1", "letmein1", "changeme",
        "flamengo", "corinthians", "palmeiras", "gabriel123", "123mudar", "1q2w3e4r",
        "q1w2e3r4", "zxcvbnm123", "asdfghjkl",
    }
)  # fmt: skip


@dataclass(frozen=True)
class AuthSettings:
    """Tunables for buska_core.auth. Override with dataclasses.replace() or a subclass."""

    password_min_length: int = 8
    password_max_length: int = 128
    common_passwords: frozenset[str] = field(default=DEFAULT_COMMON_PASSWORDS)
    breach_check_enabled: bool = True
    breach_check_url: str = "https://api.pwnedpasswords.com/range/"
    breach_check_timeout_seconds: float = 2.0

    login_free_failures: int = 4
    login_base_delay_seconds: int = 30
    login_max_delay_seconds: int = 15 * 60
    # Failures older than this stop counting: the streak restarts.
    login_failure_window: timedelta = timedelta(days=1)
    login_key_max_length: int = 160

    reset_token_ttl: timedelta = timedelta(hours=1)
    reset_link_path: str = "/redefinir-senha/"

    password_change_max_failures: int = 5
    password_change_lockout: timedelta = timedelta(minutes=15)
