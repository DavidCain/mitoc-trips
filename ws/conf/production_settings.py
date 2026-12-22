"""Production settings"""

import os

DEBUG = False

ALLOWED_HOSTS = [os.environ["DJANGO_ALLOWED_HOST"]]

# TODO: This is legacy, we needn't support it once moving off EC2.
if os.getenv("EC2_IP"):
    ALLOWED_HOSTS.append(os.environ["EC2_IP"])

ADMINS = (("David Cain", "davidjosephcain@gmail.com"),)

ACCOUNT_EMAIL_VERIFICATION = "mandatory"
ALLAUTH_TRUSTED_PROXY_COUNT = 1  # nginx is our proxy!

MAILERS: dict[str, dict[str, str | dict[str, bool | str]]] = {
    "default": {
        "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
        "OPTIONS": {
            "host": "email-smtp.us-east-1.amazonaws.com",
            "use_tls": True,
            "username": os.environ["SES_USER"],
            "password": os.environ["SES_PASSWORD"],
        },
    },
}

PASSWORD_HASHERS = [
    # FIPS-140 compliant, sensible enough for our application.
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    # When switching to containerized deployment, consider making this first:
    # Requires the `argon2` extra for Django. RAM intensive.
    # "django.contrib.auth.hashers.Argon2PasswordHasher",
]
