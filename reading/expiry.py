SESSION_TTL_SECONDS = 30


def calculate_expiry(opened_at):
    return opened_at + SESSION_TTL_SECONDS


def session_is_expired(expires_at, now):
    return now >= expires_at
