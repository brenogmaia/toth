from .base import *  # noqa: F401, F403

DEBUG = env.bool("DJANGO_DEBUG", default=True)  # noqa: F405
WHITENOISE_USE_FINDERS = DEBUG
