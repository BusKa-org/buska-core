"""Firebase Admin SDK initialization. Needs the ``firebase`` extra."""

import json
import logging
import os

import firebase_admin
from firebase_admin import credentials

from buska_core.config import Settings

logger = logging.getLogger(__name__)


def init_firebase(settings: Settings) -> None:
    """Initialize the default Firebase app once per process.

    Credentials come from the FIREBASE_CREDENTIALS env var (service-account
    JSON), falling back to settings.FIREBASE_CREDENTIALS_FILE. In development
    a missing file only logs a warning; in production it raises.
    """
    if firebase_admin._apps:
        return

    if settings.FIREBASE_CREDENTIALS:
        cred = credentials.Certificate(json.loads(settings.FIREBASE_CREDENTIALS))
        firebase_admin.initialize_app(cred)
        logger.info("Firebase initialized from environment variable.")
        return

    if settings.DEBUG and not os.path.exists(settings.FIREBASE_CREDENTIALS_FILE):
        logger.warning("Firebase credentials not found; Firebase not initialized.")
        return

    cred = credentials.Certificate(settings.FIREBASE_CREDENTIALS_FILE)
    firebase_admin.initialize_app(cred)
    logger.info("Firebase initialized from local file.")
