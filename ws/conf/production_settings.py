"""Production settings"""

import os

DEBUG = False

ALLOWED_HOSTS = [os.environ["DJANGO_ALLOWED_HOST"]]

# TODO: This is legacy, we needn't support it once moving off EC2.
if os.getenv("EC2_IP"):
    ALLOWED_HOSTS.append(os.environ["EC2_IP"])

ADMINS = (("David Cain", "davidjosephcain@gmail.com"),)

ACCOUNT_EMAIL_VERIFICATION = "mandatory"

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

# (Django defaults, for now)
# Consider using Argon2 eventually: https://docs.djangoproject.com/en/2.2/topics/auth/passwords/)
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.BCryptSHA256PasswordHasher",
]
