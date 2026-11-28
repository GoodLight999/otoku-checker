"""Shared Gemini configuration for the update job and its health check."""
import os

from google import genai
from google.genai import types


def configured_model():
    model = os.getenv("GEMINI_MODEL_ID", "").strip()
    return "gemini-3.8-flash" if model in ("", "gemini-flash-latest") else model


def create_client():
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured")
    return genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=180000))
