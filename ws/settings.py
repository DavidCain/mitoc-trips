import logging
import os
from pathlib import Path
from typing import assert_never

import sentry_sdk
from django.utils.csp import CSP
from sentry_sdk.integrations.celery import CeleryIntegration
from sentry_sdk.integrations.django import DjangoIntegration
from sentry_sdk.integrations.logging import LoggingIntegration

from ws.conf import environments

# (Reads from env var WS_MODE)
WS_MODE = environments.get_ws_mode()

# The Docker build process calls a few Django commands *before* secrets are available.
# We'll eventually refactor so that `settings.py` does not have to eagerly load secrets.
# But until then, support a single env var to set local mode *with* default local secrets.
if os.environ.get("WS_DJANGO_LOCAL"):
    environments.load_local_env_vars()


# Configure Sentry right away so that any other errors are captured!
# TODO: This should probably be done at worker startup instead...
if os.environ["SENTRY_DSN"]:
    # See: https://docs.sentry.io/platforms/python/integrations/django/
    sentry_sdk.init(
        dsn=os.environ["SENTRY_DSN"],
        integrations=[
            # Might as well be explicit; these aren't explicited needed in v3.
            DjangoIntegration(),
            CeleryIntegration(),
            # Be sure to consider logged errors as Sentry issues
            # (on v2, this was the default!)
            # https://docs.sentry.io/platforms/python/integrations/logging/
            LoggingIntegration(event_level=logging.ERROR),
        ],
    )

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]

UNSUBSCRIBE_SECRET_KEY = os.environ["UNSUBSCRIBE_SECRET_KEY"]

# This secret is used as part of a complete seed for a pseudo-random number generator
# Since random.random is not suitable for cryptographic applications, we use
# a separate secret key rather than re-use SECRET_KEY
PRNG_SEED_SECRET = os.environ["PRNG_SEED_SECRET"]

MEMBERSHIP_SECRET_KEY = os.environ["MEMBERSHIP_SECRET_KEY"]

GEARDB_SECRET_KEY = os.environ["GEARDB_SECRET_KEY"]

WS_LOTTERY_LOG_DIR = os.environ["WS_LOTTERY_LOG_DIR"]

SERVER_EMAIL = "no-reply@mitoc.org"
DEFAULT_FROM_EMAIL = "mitoc-trips@mit.edu"

BASE_DIR = os.path.dirname(os.path.dirname(__file__))
PROJECT_ROOT = os.path.normpath(os.path.dirname(__file__))

NODE_MODULES = os.path.join(BASE_DIR, "node_modules")

STATIC_URL = "/static/"
STATIC_ROOT = os.path.join(BASE_DIR, "static")

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "ws.storage.ManifestStorage",
    },
}

STATICFILES_DIRS = [
    # For the legacy frontend, just put all the files directly in static root
    NODE_MODULES,
]

STATICFILES_FINDERS = (
    "django.contrib.staticfiles.finders.FileSystemFinder",
    "django.contrib.staticfiles.finders.AppDirectoriesFinder",
    "pipeline.finders.ManifestFinder",
)

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "pwned_passwords_django.validators.PwnedPasswordsValidator"}
]

LOGIN_REDIRECT_URL = "/"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.postgres",
    "django.contrib.staticfiles",
    "django.contrib.sites",
    "phonenumber_field",
    "allauth",
    "allauth.account",
    "allauth.socialaccount",
    "allauth.socialaccount.providers.google",
    "crispy_forms",
    "crispy_bootstrap3",
    "pipeline",
    "ws.apps.TripsConfig",
]
try:
    # The debug toolbar is always absent in prod, but optional for local development!
    import debug_toolbar  # pylint: disable=unused-import  # ruff: ignore[unused-import]
except ImportError:
    pass
else:
    INSTALLED_APPS.append("debug_toolbar")


CRISPY_TEMPLATE_PACK = "bootstrap3"

PHONENUMBER_DEFAULT_REGION = "US"
PHONENUMBER_DEFAULT_FORMAT = "INTERNATIONAL"  # (More human-readable than E.164)

# A list of known "bad" passwords for which we don't want to hit the HIBP API.
# This will *never* be honored in production -- it's just a local testing tool.
# (Used to test with garbage passwords, avoiding the "change your password!" flow)
ALLOWED_BAD_PASSWORDS: tuple[str, ...] = ()

# It's expected that the settings module define this directly.
# Still, to minimize reliance on wildcard imports, default to off.
DEBUG = False

# 32 bit signed integers (default before Django 3.2) are plenty big enough for our purposes.
DEFAULT_AUTO_FIELD = "django.db.models.AutoField"

# If working locally, quick start commands:
# CREATE USER ws WITH PASSWORD 'password';
# CREATE DATABASE ws;
# GRANT ALL PRIVILEGES ON DATABASE ws TO ws;
# ALTER USER ws CREATEDB;

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["DATABASE_NAME"],
        "USER": os.environ["DATABASE_USER"],
        "PASSWORD": os.environ["DATABASE_PASSWORD"],
        "HOST": os.environ["DATABASE_HOST"],
        "PORT": os.environ["DATABASE_PORT"],
    },
}


MIDDLEWARE = [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.common.CommonMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "ws.middleware.PrefetchGroupsMiddleware",
    "ws.middleware.ParticipantMiddleware",
    "ws.middleware.CustomMessagesMiddleware",
]
if "debug_toolbar" in INSTALLED_APPS:
    MIDDLEWARE.append("debug_toolbar.middleware.DebugToolbarMiddleware")

AUTHENTICATION_BACKENDS = (
    # `allauth` specific authentication methods, such as login by e-mail
    "allauth.account.auth_backends.AuthenticationBackend",
)

_SENTRY_INGEST_DOMAIN = "https://o48861.ingest.us.sentry.io"
SECURE_CSP = {
    "base-uri": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
    "default-src": [CSP.SELF],
    "font-src": [CSP.SELF],
    "connect-src": [
        CSP.SELF,
        _SENTRY_INGEST_DOMAIN,
    ],
    "img-src": [
        CSP.SELF,
        "https:",  # (Trip descriptions sometimes directly reference misc images)
        "https://www.gravatar.com/",
    ],
    "script-src": [
        CSP.SELF,
        CSP.NONCE,
        CSP.UNSAFE_EVAL,  # Used by AngularJS itself. =(
    ],
    "style-src": [
        CSP.SELF,
        # To rid ourselves of this unsafe setting, we would need to:
        # 1. Move away from `style=` attributes on tags.
        # 2. Drop Bootstrap v3
        CSP.UNSAFE_INLINE,  # TODO: Move away from inline `style=` attributes.
        # CSP.NONCE,  # Cannot include, or browsers will ignore previous UNSAFE_INLINE
    ],
    "report-uri": f"{_SENTRY_INGEST_DOMAIN}/api/104648/security/?sentry_key=8ca35907a538416cbfad696d187acdc0",
}

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [os.path.join(PROJECT_ROOT, "templates")],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.contrib.auth.context_processors.auth",
                "django.template.context_processors.csp",
                "django.template.context_processors.debug",
                "django.template.context_processors.i18n",
                "django.template.context_processors.media",
                "django.template.context_processors.static",
                "django.template.context_processors.request",
                "django.contrib.messages.context_processors.messages",
                "ws.context_processors.participant_and_groups",
                "ws.context_processors.angular_templates",
            ],
            "debug": DEBUG,
        },
    }
]

SITE_ID = 1

# Log in with only email
ACCOUNT_LOGIN_METHODS = {"email"}
ACCOUNT_SIGNUP_FIELDS = ["email*", "password1*", "password2*"]
ACCOUNT_UNIQUE_EMAIL = True

# Just click the link to verify
ACCOUNT_CONFIRM_EMAIL_ON_GET = True

# Always "remember me"
ACCOUNT_SESSION_REMEMBER = True

SOCIALACCOUNT_AUTO_SIGNUP = True
SOCIALACCOUNT_ADAPTER = "ws.social.TrustGoogleEmailOwnershipAdapter"

SOCIALACCOUNT_PROVIDERS = {
    "google": {
        "APP": {
            "client_id": "105568993872-llfunbenb7fndfl17b7bk4mv7uq1jgd5.apps.googleusercontent.com",
            "secret": os.environ.get("GOOGLE_OAUTH_SECRET_KEY", ""),
            "key": "",
        },
        "SCOPE": ["email"],
        "AUTH_PARAMS": {"access_type": "online"},
    }
}

BURSAR_NAME = os.environ["BURSAR_NAME"]

ROOT_URLCONF = "ws.urls"

WSGI_APPLICATION = "ws.wsgi.application"


# Docusign
# ========
# The "integrator key" is the only constant *shared* between demo & production!
DOCUSIGN_INTEGRATOR_KEY = os.environ["DOCUSIGN_INTEGRATOR_KEY"]
# The host used for authenticating *accounts* (e.g. for JWT consent)
DOCUSIGN_ACCOUNT_HOST = os.environ["DOCUSIGN_ACCOUNT_HOST"]  # account{-d,}.docusign.com
# The host for the REST API (https://developers.docusign.com/platform/api-endpoint-base-paths)
DOCUSIGN_HOST = os.environ["DOCUSIGN_HOST"]  # "{na2,demo}.docusign.net"
# Comes from "Apps and Keys" in the Docusign admin API (under "My Account Information")
DOCUSIGN_API_ACCOUNT_ID = os.environ["DOCUSIGN_API_ACCOUNT_ID"]
# Can be obtained directly from the user's profile (*or* listing all users)
DOCUSIGN_API_USER_GUID = os.environ["DOCUSIGN_API_USER_GUID"]
# *Public* key is uploaded to "Service Integration" in "Apps and Keys"
# FOR NOW, just hardcode a file. In the future, we won't have this in an env var...
DOCUSIGN_RSA_PRIVATE_KEY = (
    Path("/etc/ssl/docusign.crt").read_text(encoding="utf-8")
    if Path("/etc/ssl/docusign.crt").exists()
    else ""
)
# The "Template" of the document that's to be signed
DOCUSIGN_WAIVER_TEMPLATE_ID = os.environ["DOCUSIGN_WAIVER_TEMPLATE_ID"]
# Hit endpoints when we successfully complete a waiver
DOCUSIGN_EVENT_NOTIFICATION: dict[str, str | list[dict[str, str]]] = {
    "url": "https://docusign.mitoc.org/members/waiver",
    "loggingEnabled": "true",
    "requireAcknowledgment": "true",
    "useSoapInterface": "false",
    "includeCertificateWithSoap": "false",
    "includeHMAC": "true",  # Include an HMAC signature in HTTP headers
    "signMessageWithX509Cert": "true",  # Enable Mutual TLS
    "includeDocuments": "false",  # No need
    "includeCertificateOfCompletion": "false",
    "includeEnvelopeVoidReason": "true",
    "includeTimeZone": "true",  # Timestamps aren't in UTC... >:(
    "includeSenderAccountAsCustomField": "true",
    "includeDocumentFields": "true",
    "envelopeEvents": [{"envelopeEventStatusCode": "completed"}],
    "recipientEvents": [{"recipientEventStatusCode": "Completed"}],
}

# Internationalization
# https://docs.djangoproject.com/en/2.2/topics/i18n/
LANGUAGE_CODE = "en-us"
TIME_ZONE = "America/New_York"
USE_I18N = True
USE_TZ = True

# Participants must update their profile information every ~6 months
MUST_UPDATE_AFTER_DAYS = 180

vendor_js = [
    # (jQuery is required by many legacy deps, but is loaded with Bootstrap 3)
    # 'jquery/dist/jquery.min.js'
    "angular/angular.js",
    "lodash/lodash.js",
    "footable/js/footable.js",
    "footable/js/footable.sort.js",
    "jquery-ui/ui/core.js",
    "jquery-ui/ui/widget.js",
    "jquery-ui/ui/mouse.js",
    "jquery-ui/ui/sortable.js",
    "jquery-ui/jquery-ui.js",
    "jquery-ui-touch-punch/jquery.ui.touch-punch.js",
    "ui-select/dist/select.js",
    "angular-sanitize/angular-sanitize.js",
    "angular-ui-sortable/dist/sortable.js",
    "js/ui-bootstrap-tpls-0.14.3.js",
]

local_js = ["js/ws/*.js", "js/footable_breakpoints.js"]

PIPELINE = {
    # For now, skip all compression.
    # Yes, it's indeed a good idea for production & reducing bandwith.
    # But avoiding compression helps us avoid global JS dependencies.
    # "JS_COMPRESSOR": "pipeline.compressors.uglifyjs.UglifyJSCompressor",
    # "CSS_COMPRESSOR": "pipeline.compressors.yuglify.YuglifyCompressor",
    "JS_COMPRESSOR": "pipeline.compressors.NoopCompressor",
    "CSS_COMPRESSOR": "pipeline.compressors.NoopCompressor",
    "JAVASCRIPT": {
        # Bootstrap JS is used on most every page (in the main menu)
        # Other JavaScript is in the process of being deprecated, so we should be able to serve just this.
        "bootstrap": {
            "source_filenames": [
                "jquery/dist/jquery.min.js",
                "bootstrap/dist/js/bootstrap.js",
            ],
            "output_filename": "js/bootstrap.js",
            "extra_context": {"defer": True},
        },
        # FontAwesome is served separately to use a data attribute hack
        # It's also served to allow its use on raw HTML pages that ignore legacy JS.
        # (Note that the hack relies on the filename containing 'fontawesome')
        "fontawesome": {
            "source_filenames": ["@fortawesome/fontawesome-free/js/all.min.js"],
            "output_filename": "js/fontawesome.js",  # WARNING: don't change.
            "extra_context": {"defer": True},
        },
        #
        # ******** WARNING: the below bundles use the legacy JavaScript frontend ******** #
        #
        # Vendor assets change very rarely, we can keep the cache a long time
        "legacy_vendor": {
            "source_filenames": vendor_js,
            "output_filename": "js/vendor.js",
            "extra_context": {"defer": True},
        },
        "legacy_app": {
            "source_filenames": local_js,
            "output_filename": "js/app.js",
            "extra_context": {"defer": True},
        },
    },
    "STYLESHEETS": {
        "app": {
            "source_filenames": [
                "css/layout.css",
                "css/footable.core.css",  # Forked... =(
                "css/footable.standalone.css",
                "bootstrap/dist/css/bootstrap.min.css",
                "ui-select/dist/select.min.css",
                # Could be deferred separately, but it's only a few KB
                "@fortawesome/fontawesome-free/css/svg-with-js.css",
            ],
            "output_filename": "css/app.css",
        }
    },
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {"format": "{levelname} {asctime} {module} {message}", "style": "{"},
        "simple": {"format": "{levelname} {message}", "style": "{"},
    },
    "handlers": {
        "file": {
            "level": "INFO",
            "class": "logging.FileHandler",
            "filename": os.environ["DJANGO_LOG_FILE"],
            "formatter": "verbose",
        }
    },
    "loggers": {
        "allauth": {"handlers": ["file"], "level": "INFO", "propagate": True},
        "django": {"handlers": ["file"], "level": "ERROR", "propagate": True},
        "ws": {"handlers": ["file"], "level": "INFO", "propagate": True},
    },
}

# Optionally, we support per-environment overrides.
# These are generally more specific than just a single env var.
if WS_MODE == environments.Mode.TEST:
    from .conf.test_settings import *  # pylint: disable=wildcard-import,unused-wildcard-import  # ruff: ignore[star-import]
elif WS_MODE == environments.Mode.LOCAL:
    from .conf.local_settings import *  # pylint: disable=wildcard-import,unused-wildcard-import  # ruff: ignore[star-import]
elif WS_MODE == environments.Mode.DEPLOYED:
    from .conf.production_settings import *  # pylint: disable=wildcard-import,unused-wildcard-import  # ruff: ignore[star-import]
else:
    assert_never(WS_MODE)

# For local development, we won't bother with HTTPS.
# In prod, we already use HSTS, so this is somewhat superfluous.
# Still, why not specify that all HTTP request should be HTTPS!
SECURE_CSP["upgrade-insecure-requests"] = not DEBUG
