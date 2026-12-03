# src/services/vacancy_first_classifier.py
# Классификатор «вакансия / не вакансия» на ONNX без transformers.
# Модель: Xenova/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7 (int8-квант).
# Логика zero-shot повторена вручную: premise + гипотезы -> логиты ->
# колонка entailment -> softmax по гипотезам -> порог.
import asyncio
import json
import os
import threading
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from src.observability.logging import get_logger

log = get_logger(__name__)

# app/api/src/services/ -> app/api/src/services/models/nli_onnx
# Переопределяется переменной окружения NLI_MODEL_DIR, если понадобится.
MODEL_DIR = Path(os.getenv(
    "NLI_MODEL_DIR",
    Path(__file__).resolve().parent / "models" / "nli_onnx",
    ))

# названия классов — единственное, что остаётся «настроечным».
# Формулировка важна: модель читает их как гипотезы на естественном языке.
LABELS = [
    "предложение работы или заказа: ищут сотрудника, есть роль и требования к кандидату",
    "новость, статья, реклама курсов или обсуждение — предложение работы отсутствует",
]
HYPOTHESIS_TEMPLATE = "Этот текст — {}."
TEXT_LIMIT = 1000   # тот же лимит, что был в pipeline-версии
THRESHOLD = 0.6     # True, если с вероятностью > 0.6 это вакансия
CLASSIFY_TIMEOUT = 30.0  # сек: страховка от вечного ожидания инференса

# fallback, если в config.json нет label2id; для XNLI-моделей порядок
# стандартный: 0=contradiction, 1=neutral, 2=entailment. После первого
# запуска сверьте с config.json — неверный индекс ломает вердикты.
ENTAILMENT_FALLBACK_ID = 2

_lock = threading.Lock()
_classifier = None


class NLIOnnx:
    """ONNX-инференс zero-shot NLI. Держится один на процесс."""

    def __init__(self, model_dir: Path):
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2  # максимум 2 потока на одну операцию (матричное умножение)
        opts.inter_op_num_threads = 1   # только 1 поток между операциями (чтобы не плодить лишние задачи)
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        onnx_path = self._find_model_file(model_dir)
        self.session = ort.InferenceSession(
            str(onnx_path), opts, providers=["CPUExecutionProvider"]
        )
        self.input_names = {i.name for i in self.session.get_inputs()}
        # выход по имени: не полагаемся на «первый попавшийся» тензор
        out_names = [o.name for o in self.session.get_outputs()]
        self.logits_output_name = next(
            (n for n in out_names if "logits" in n.lower()), out_names[0]
        )

        self.tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding()  # паддинг до длины самой длинной пары в батче

        self.entailment_id = ENTAILMENT_FALLBACK_ID
        cfg_path = model_dir / "config.json"
        if cfg_path.exists():
            label2id = json.loads(cfg_path.read_text(encoding="utf-8")).get("label2id") or {}
            if "entailment" in label2id:
                self.entailment_id = int(label2id["entailment"])

        # Прогрев: первый run может выполнять ленивую инициализацию графа,
        # поэтому делаем его здесь — после «загружен» модель реально готова.
        warmup = "Ищем Python-разработчика, опыт 3 года, знание SQL."
        t0 = time.monotonic()
        self._classify_sync(warmup)
        log.info(
            "ONNX zero-shot классификатор загружен и прогрет: %s (warmup %.2fs)",
            model_dir, time.monotonic() - t0,
        )

    @staticmethod
    def _find_model_file(model_dir: Path) -> Path:
        # ищем квантованный файл и в onnx/, и в корне каталога
        candidates = sorted(model_dir.glob("**/*model_quantized*.onnx"))
        if not candidates:
            candidates = sorted(model_dir.glob("**/*.onnx"))
        if not candidates:
            raise FileNotFoundError(
                f"ONNX-модель не найдена в {model_dir}. "
                f"Запустите: make download-local-model"
            )
        return candidates[0]

    def _run(self, encodings) -> np.ndarray:
        """Прогон пар через ONNX-сессию, возвращает логиты [batch, num_classes]."""
        feed = {}
        if "input_ids" in self.input_names:
            feed["input_ids"] = np.array([e.ids for e in encodings], dtype=np.int64)
        if "attention_mask" in self.input_names:
            feed["attention_mask"] = np.array([e.attention_mask for e in encodings], dtype=np.int64)
        if "token_type_ids" in self.input_names:
            # DeBERTa token_type_ids не использует — в графе их может не быть,
            # поэтому подаём только если ONNX-сессия их реально ждёт
            feed["token_type_ids"] = np.array([e.type_ids for e in encodings], dtype=np.int64)

        logits = self.session.run([self.logits_output_name], feed)[0]

        if logits.ndim == 3:
            # Выход без пулинга: [batch, seq_len, num_classes].
            # Усредняем по токенам с учётом attention_mask.
            mask = np.array(
                [e.attention_mask for e in encodings], dtype=np.float32
            )[..., None]
            logits = (logits * mask).sum(axis=1) / np.clip(mask.sum(axis=1), 1.0, None)
        elif logits.ndim != 2:
            raise ValueError(
                f"Неожиданная форма выхода модели: {logits.shape}; "
                "ожидались [batch, num_classes] или [batch, seq_len, num_classes]"
            )
        return logits

    def _classify_sync(self, text: str) -> bool:
        t0 = time.monotonic()
        premise = text[:TEXT_LIMIT]
        encodings = self.tokenizer.encode_batch([
            (premise, HYPOTHESIS_TEMPLATE.format(label)) for label in LABELS
        ])

        logits = self._run(encodings)  # shape [len(LABELS), 3]
        entail = logits[:, self.entailment_id]

        # softmax по двум гипотезам — эквивалент zero-shot pipeline
        exp = np.exp(entail - entail.max())
        probs = exp / exp.sum()

        top = int(np.argmax(probs))
        result = top == 0 and float(probs[top]) > THRESHOLD  # LABELS[0] = «вакансия»

        log.debug(
            "nli classify len=%d took %.3fs probs=%s result=%s",
            len(text), time.monotonic() - t0, np.round(probs, 3).tolist(), result,
        )
        return result


def _ensure_model():
    global _classifier
    if _classifier is None:
        with _lock:
            if _classifier is None:          # double-checked locking
                _classifier = NLIOnnx(MODEL_DIR)
                log.info("ONNX zero-shot классификатор готов к работе")
    return _classifier


def _classify_sync(text: str) -> bool:
    return _ensure_model()._classify_sync(text)


async def is_vacancy_ml(text: str) -> bool:
    """True — есть шанс, что это вакансия: уезжает в GigaChat на полный скоринг.
    False — модель уверена, что это статья/новость/реклама.
    При любой ошибке возвращает True (fail-open): текст не теряется."""
    if not (text or "").strip():
        return False
    try:
        # CPU-инференс блокирует event loop — уводим в отдельный поток.
        # Таймаут страхует от вечного ожидания: поток с инференсом при
        # таймауте продолжит считать в фоне, но цикл не зависнет.
        return await asyncio.wait_for(
            asyncio.to_thread(_classify_sync, text),
            timeout=CLASSIFY_TIMEOUT,
        )
    except asyncio.TimeoutError:
        log.warning("ONNX classify timeout (%ss) — fail-open", CLASSIFY_TIMEOUT)
        return True
    except Exception:
        log.exception("ONNX classifier failed — пропускаем текст дальше, решит LLM")
        return True
