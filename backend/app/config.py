from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent


@dataclass(frozen=True)
class Settings:
    model_provider: str = os.getenv("MODEL_PROVIDER", "local")
    bedrock_model_id: str = os.getenv(
        "BEDROCK_MODEL_ID", "anthropic.claude-3-5-sonnet-20241022-v2:0"
    )
    aws_region: str = os.getenv("AWS_REGION", "eu-west-1")
    data_dir: Path = Path(os.getenv("DATA_DIR", str(ROOT_DIR / "data")))
    sample_data_dir: Path = Path(
        os.getenv("SAMPLE_DATA_DIR", str(ROOT_DIR / "sample_data"))
    )
    evaluation_dir: Path = Path(
        os.getenv("EVALUATION_DIR", str(ROOT_DIR / "evaluation"))
    )
    viewer_api_key: str = os.getenv("VIEWER_API_KEY", "demo-viewer-key-change-me")
    operator_api_key: str = os.getenv("OPERATOR_API_KEY", "demo-operator-key-change-me")
    admin_api_key: str = os.getenv("ADMIN_API_KEY", "demo-admin-key-change-me")
    rate_limit_per_minute: int = int(os.getenv("RATE_LIMIT_PER_MINUTE", "120"))
    retrieval_top_k: int = int(os.getenv("RETRIEVAL_TOP_K", "4"))
    retrieval_min_score: float = float(os.getenv("RETRIEVAL_MIN_SCORE", "0.18"))
    input_price_per_1k_usd: float = float(os.getenv("INPUT_PRICE_PER_1K_USD", "0.003"))
    output_price_per_1k_usd: float = float(
        os.getenv("OUTPUT_PRICE_PER_1K_USD", "0.015")
    )
    request_timeout_seconds: float = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def chroma_dir(self) -> Path:
        return self.data_dir / "chroma"

    @property
    def mlflow_dir(self) -> Path:
        return self.data_dir / "mlruns"

    @property
    def provider_label(self) -> str:
        if self.model_provider == "bedrock":
            return "aws-bedrock"
        return "local-extractive"

    @property
    def model_label(self) -> str:
        if self.model_provider == "bedrock":
            return self.bedrock_model_id
        return "deterministic-extractive-v1 (not an LLM)"


def get_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return settings
