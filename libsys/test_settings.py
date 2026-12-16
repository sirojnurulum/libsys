import os

os.environ.setdefault("DEBUG", "1")
os.environ.setdefault("SECRET_KEY", "x" * 64)

from .settings import *
