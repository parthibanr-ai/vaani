import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = ROOT / "data"
LIVE_MODEL = os.getenv("LIVE_MODEL", "gemini-3.8-live")
KNOWLEDGE_PROVIDER = os.getenv("KNOWLEDGE_PROVIDER", "local")
STORE = os.getenv("STORE", "memory")
PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "")
GE_ENGINE_ID = os.getenv("GE_ENGINE_ID", "")
GE_LOCATION = os.getenv("GE_LOCATION", "global")
ACCESS_CODE = os.getenv("ACCESS_CODE", "")
