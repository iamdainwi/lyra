"""Settings are read at import time, so give them test values first."""
import os

os.environ.update(
    DATABASE_URL="sqlite://",
    OLLAMA_BASE_URL="http://localhost:11434",
    OLLAMA_LLM_MODEL="test-model",
    OLLAMA_API_KEY="test",
    SUPABASE_URL="https://project.supabase.test",
    SUPABASE_JWT_SECRET="test-legacy-secret-at-least-32-characters",
)
