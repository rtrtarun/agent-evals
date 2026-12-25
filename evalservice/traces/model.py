"""PL19 pass 2: person names and places, found by a local named-entity model (D8).

    model = load()                    # raises ModelUnavailable; never downloads anything
    model.find(text)                  # [(start, end, "PERSON" | "LOCATION")]

The model is Presidio's analyzer over the spaCy pipeline en_core_web_sm, both pinned in
requirements-service.txt, the model wheel by sha256 (owner decision, 2026-12-25). It runs
in this process; no text leaves it (PL19.R7).

- Only Presidio's spaCy recognizer is registered, for PERSON and LOCATION. spaCy's GPE, LOC
  and FAC labels all count as LOCATION, so streets and buildings are caught too.
- Any hit at or above THRESHOLD is redacted. The spaCy recognizer scores every hit 0.85,
  so in practice every entity the model finds is redacted: missing personal data costs more
  than an extra placeholder.
- Results are cached by sha256(text) and the model version (PL19.R7). spaCy on a CPU gives
  the same entities for the same text, and the cache makes that hold within a process even
  if a later library changed it.
- A model that is missing, or not the pinned version, is unavailable. Presidio would
  download a missing spaCy model, so this module checks first and refuses instead.
"""
import hashlib
import threading
from collections import OrderedDict

MODEL = "en_core_web_sm"
MODEL_VERSION = "3.8.0"       # the wheel pinned in requirements-service.txt
ENTITIES = ("PERSON", "LOCATION")
THRESHOLD = 0.3
CACHE_SIZE = 4096

_lock = threading.Lock()
_loaded = None


class ModelUnavailable(Exception):
    """The model pass cannot run here; the caller holds the draft back (PL19.R8)."""


class NerModel:
    def __init__(self, analyzer, version):
        self._analyzer = analyzer
        self.version = version
        self._cache = OrderedDict()
        self._cache_lock = threading.Lock()

    def find(self, text):
        if not text.strip():
            return []
        key = hashlib.sha256(text.encode("utf-8")).hexdigest()
        with self._cache_lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return list(self._cache[key])
        found = tuple(sorted({(r.start, r.end, r.entity_type) for r in self._analyzer.analyze(
            text, language="en", entities=list(ENTITIES), score_threshold=THRESHOLD)}))
        with self._cache_lock:
            self._cache[key] = found
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
        return list(found)


def load():
    """The model, loaded once per process. Raises ModelUnavailable; a failed load is not
    remembered, so a later job tries again."""
    global _loaded
    with _lock:
        if _loaded is None:
            _loaded = _build()
        return _loaded


def _build():
    try:
        from importlib.metadata import version as installed
        import spacy
        from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
        from presidio_analyzer.nlp_engine import NerModelConfiguration, SpacyNlpEngine
        from presidio_analyzer.nlp_engine.ner_model_configuration import (
            MODEL_TO_PRESIDIO_ENTITY_MAPPING)
        from presidio_analyzer.predefined_recognizers import SpacyRecognizer
    except ImportError as error:
        raise ModelUnavailable(f"the redaction model's packages are not installed ({error.name}); "
                               "see requirements-service.txt") from error
    if not spacy.util.is_package(MODEL):
        raise ModelUnavailable(f"spaCy model {MODEL} is not installed; it is never downloaded "
                               "at run time (see requirements-service.txt)")
    found = installed(MODEL)
    if found != MODEL_VERSION:
        raise ModelUnavailable(f"spaCy model {MODEL} is {found}, not the pinned {MODEL_VERSION}")
    mapping = {**MODEL_TO_PRESIDIO_ENTITY_MAPPING, "FAC": "LOCATION"}
    engine = SpacyNlpEngine(models=[{"lang_code": "en", "model_name": MODEL}],
                            ner_model_configuration=NerModelConfiguration(
                                model_to_presidio_entity_mapping=mapping))
    try:
        engine.load()
    except Exception as error:   # a broken install, not enough memory
        raise ModelUnavailable(f"spaCy model {MODEL} failed to load: {error}") from error
    registry = RecognizerRegistry(supported_languages=["en"])
    registry.add_recognizer(SpacyRecognizer(supported_language="en",
                                            supported_entities=list(ENTITIES)))
    analyzer = AnalyzerEngine(nlp_engine=engine, registry=registry, supported_languages=["en"])
    return NerModel(analyzer, f"presidio-analyzer {installed('presidio-analyzer')}, "
                              f"{MODEL} {found}")
