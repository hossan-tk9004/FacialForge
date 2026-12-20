"""Reload-safe public entry point for current-scene Shape Key sculpting."""
import importlib
from . import live_sculpt
live_sculpt = importlib.reload(live_sculpt)
from .live_sculpt import *
