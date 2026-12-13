PUBLISH_VALIDATORS = []
PUBLISH_ACTIONS = []
ANNOUNCEMENT_ENRICHERS = []


def _register(registry, callback):
    if callback not in registry:
        registry.append(callback)


def register_publish_validator(callback):
    _register(PUBLISH_VALIDATORS, callback)


def register_publish_action(callback):
    _register(PUBLISH_ACTIONS, callback)


def register_announcement_enricher(callback):
    _register(ANNOUNCEMENT_ENRICHERS, callback)


def validate_publish(event):
    for callback in PUBLISH_VALIDATORS:
        callback(event)


def published(event):
    for callback in PUBLISH_ACTIONS:
        callback(event)


def enrich_announcement(event, user, payload):
    for callback in ANNOUNCEMENT_ENRICHERS:
        enriched = callback(event, user, payload)
        if enriched is not None:
            payload = enriched
    return payload
