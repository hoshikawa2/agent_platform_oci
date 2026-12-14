from __future__ import annotations

import logging
from typing import Any

from .composite_publisher import CompositeAnalyticsPublisher
from .publisher import AnalyticsPublisher, NoopAnalyticsPublisher
from .queued_publisher import QueuedAnalyticsPublisher

logger = logging.getLogger("agent_framework.analytics.factory")


def _split_csv(value: str | None) -> list[str]:
    return [item.strip().lower() for item in (value or "").split(",") if item.strip()]


def create_analytics_publisher(settings: Any | None = None) -> AnalyticsPublisher:
    """Cria publisher conforme env/config.

    Variáveis novas compatíveis:
    - ENABLE_ANALYTICS=true|false
    - ANALYTICS_PROVIDERS=oci_streaming,pubsub
    - GCP_PUBSUB_TOPIC_PATH=projects/.../topics/...
    - AGENT_PUBSUB_TOPIC=projects/.../topics/...   # compatibilidade FIRST/TIM
    - GCP_PROJECT_ID=... + GCP_PUBSUB_TOPIC=...
    """
    if settings is None:
        from agent_framework.config.settings import settings as default_settings
        settings = default_settings

    analytics_enabled = bool(getattr(settings, "ENABLE_ANALYTICS", False))
    langfuse_enabled = bool(getattr(settings, "ENABLE_LANGFUSE", False))

    # Historicamente o observer era usado para enviar IC/NOC/GRL ao Langfuse
    # mesmo quando o pipeline de analytics/streaming não estava habilitado.
    # Portanto, ENABLE_LANGFUSE=true também ativa o publisher Langfuse do observer.
    if not analytics_enabled and not langfuse_enabled:
        return NoopAnalyticsPublisher()

    providers = _split_csv(getattr(settings, "ANALYTICS_PROVIDERS", "")) or ["oci_streaming"]
    if langfuse_enabled and "langfuse" not in providers:
        providers.insert(0, "langfuse")

    # Se analytics geral estiver desligado, publica somente no Langfuse para
    # evitar inicializar OCI Streaming/PubSub por engano em ambientes locais.
    if not analytics_enabled:
        providers = [p for p in providers if p in {"langfuse", "noop", "none"}] or ["langfuse"]
    publishers: list[AnalyticsPublisher] = []

    for provider in providers:
        try:
            if provider == "langfuse":
                from .providers.langfuse import LangfuseAnalyticsPublisher
                publishers.append(LangfuseAnalyticsPublisher(settings=settings))
            elif provider == "oci_streaming":
                from .providers.oci_streaming import OCIStreamingAnalyticsPublisher
                publishers.append(OCIStreamingAnalyticsPublisher(settings=settings))
            elif provider in {"pubsub", "gcp_pubsub", "gcp"}:
                from .providers.pubsub import PubSubAnalyticsPublisher
                topic = (
                    getattr(settings, "GCP_PUBSUB_TOPIC_PATH", None)
                    or getattr(settings, "AGENT_PUBSUB_TOPIC", None)
                )
                provider_timeout = float(getattr(settings, "GCP_PUBSUB_TIMEOUT_SECONDS", 30.0) or 30.0)
                sink_timeout = float(getattr(settings, "ANALYTICS_SINK_TIMEOUT_SECONDS", 2.0) or 2.0)
                publishers.append(
                    PubSubAnalyticsPublisher(
                        topic_path=topic,
                        timeout_seconds=min(provider_timeout, sink_timeout * 0.8),
                    )
                )
            elif provider in {"noop", "none"}:
                publishers.append(NoopAnalyticsPublisher())
            else:
                logger.warning("analytics.provider_ignored provider=%s", provider)
        except Exception:
            logger.exception("analytics.provider_init_failed provider=%s", provider)

    if not publishers:
        # Sem este log, "analytics ligado mas todos os providers falharam" fica
        # indistinguivel de "analytics desligado": o publisher no-op descarta
        # IC/NOC/GRL em silencio ate o processo ser reiniciado.
        logger.error(
            "analytics.no_publisher_available providers=%s enable_analytics=%s "
            "enable_langfuse=%s; telemetria sera descartada ate o proximo restart",
            ",".join(providers),
            analytics_enabled,
            langfuse_enabled,
        )
        return NoopAnalyticsPublisher()
    sink_timeout = float(getattr(settings, "ANALYTICS_SINK_TIMEOUT_SECONDS", 2.0) or 2.0)
    max_attempts = int(getattr(settings, "ANALYTICS_SINK_MAX_ATTEMPTS", 2) or 2)
    publisher: AnalyticsPublisher = CompositeAnalyticsPublisher(
        publishers,
        fail_silent=bool(getattr(settings, "ANALYTICS_FAIL_SILENT", True)),
        sink_timeout_seconds=sink_timeout,
        max_attempts=max_attempts,
        retry_base_delay_seconds=float(getattr(settings, "ANALYTICS_RETRY_BASE_DELAY_SECONDS", 0.1) or 0.1),
        retry_max_delay_seconds=float(getattr(settings, "ANALYTICS_RETRY_MAX_DELAY_SECONDS", 1.0) or 1.0),
        circuit_breaker_failure_threshold=int(getattr(settings, "ANALYTICS_CIRCUIT_FAILURE_THRESHOLD", 5) or 5),
        circuit_breaker_reset_seconds=float(getattr(settings, "ANALYTICS_CIRCUIT_RESET_SECONDS", 30.0) or 30.0),
    )

    if not bool(getattr(settings, "ANALYTICS_ASYNC_QUEUE_ENABLED", True)):
        return publisher

    return QueuedAnalyticsPublisher(
        publisher,
        capacity=int(getattr(settings, "ANALYTICS_QUEUE_CAPACITY", 2000) or 2000),
        shutdown_timeout_seconds=float(getattr(settings, "ANALYTICS_QUEUE_SHUTDOWN_TIMEOUT_SECONDS", 3.0) or 3.0),
    )
