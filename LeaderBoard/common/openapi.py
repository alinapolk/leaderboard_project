"""Small helper for documenting dynamic APIViews in the generated OpenAPI schema.

Concrete request and response fields live in ``docs/api/frontend-integration.md``.
This helper keeps APIView operations present in OpenAPI when they intentionally
return hand-built JSON instead of DRF serializer instances.
"""

import hashlib

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_view


def document_api_view(tag, summary, methods, *, body_methods=(), body_media_types=None, response_types=None):
    """Attach operation metadata to APIViews that build JSON responses manually."""
    operations = {}
    for method in methods:
        normalized = method.lower()
        response_type = (response_types or {}).get(normalized, OpenApiTypes.ANY)
        if isinstance(response_type, dict):
            responses = {(200, media_type): schema for media_type, schema in response_type.items()}
            if normalized == 'post':
                responses.update({(201, media_type): schema for media_type, schema in response_type.items()})
        elif normalized == 'delete':
            responses = {204: None}
        else:
            responses = {200: response_type}
            if normalized == 'post':
                responses[201] = response_type
        operation = {
            'tags': [tag],
            'summary': f'{summary} — {normalized.upper()}',
            'operation_id': f'{tag}_{hashlib.sha1(summary.encode()).hexdigest()[:8]}_{normalized}',
            'responses': responses,
        }
        if normalized in body_methods:
            media_type = (body_media_types or {}).get(normalized)
            operation['request'] = {media_type: OpenApiTypes.ANY} if media_type else OpenApiTypes.ANY
        else:
            operation['request'] = None
        operations[normalized] = extend_schema(**operation)
    return extend_schema_view(**operations)


def document_action_view(base_view, method, operation_id, summary):
    """Create a documented APIView subclass for one action-backed URL."""
    base_method = getattr(base_view, method)

    def action_method(self, *args, **kwargs):
        return base_method(self, *args, **kwargs)

    action_method.__name__ = method
    action_method.__qualname__ = f'{base_view.__name__}_{operation_id}_{method}'
    documented_method = extend_schema(
        operation_id=operation_id, summary=summary, request=None, responses=OpenApiTypes.ANY
    )(action_method)
    action_view = type(
        f'{base_view.__name__}_{operation_id}',
        (base_view,),
        {'__module__': base_view.__module__, method: documented_method},
    )
    return action_view.as_view()
