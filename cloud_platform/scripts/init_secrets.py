"""Generate an Argon2 admin hash and a session secret; prints values, never stores them."""
import argparse
import secrets

from argon2 import PasswordHasher

parser = argparse.ArgumentParser()
parser.add_argument("--password", help="admin password; omit to prompt securely")
args = parser.parse_args()
password = args.password or input("Admin password: ")
if len(password) < 12:
    raise SystemExit("password must contain at least 12 characters")
print(f"CLOUD_ADMIN_PASSWORD_HASH={PasswordHasher().hash(password)}")
print(f"CLOUD_SESSION_SECRET={secrets.token_urlsafe(48)}")
