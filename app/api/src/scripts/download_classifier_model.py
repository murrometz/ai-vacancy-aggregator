from pathlib import Path

from huggingface_hub import snapshot_download

MODEL_DIR = Path(__file__).resolve().parent.parent / "services" / "models" / "nli_onnx"

snapshot_download(
    "Xenova/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7",
    revision="main",  # лучше: подставьте конкретный commit SHA из репозитория
    local_dir=MODEL_DIR,
    allow_patterns=[
        "onnx/*model_quantized*.onnx", "onnx/**/*model_quantized*.onnx",
        "tokenizer.json", "tokenizer_config.json", "config.json",
        "special_tokens_map.json", "spm.model",
    ],
)
print(f"OK: {MODEL_DIR}")
