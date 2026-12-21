"""OpenAI-compatible LAN chat transport. No prompt construction or persistence."""
from __future__ import annotations

import http.client
import json
import logging
import os
import re
import ssl
from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import urlsplit


class LLMError(RuntimeError):
    """Safe diagnostic for the caller."""


class RequestContainsKey(LLMError):
    """Request blocked before transmission."""


class UnsupportedScheme(LLMError):
    """Only HTTP and HTTPS are supported."""


class ReplyTooLarge(LLMError):
    """The response exceeded the wire limit before JSON decoding."""


_MAX_REPLY_BYTES = 2 * 1024 * 1024


class _HTTPStatus(Exception):
    """Only the numeric response status crosses the HTTP boundary."""


_BEARER = re.compile(r'\bBearer\s+\S+', re.IGNORECASE)
_AUTH_HEADER = re.compile(r'(?:\b|\\n)(?:proxy-)?authorization\s*:', re.IGNORECASE)
_active_key = ContextVar('llm_key', default=None)
_LOG_FIELDS = frozenset(vars(logging.LogRecord('', 0, '', 0, '', (), None)))


class _Redact(logging.Filter):
    source = None

    def key(self):
        key = _active_key.get()
        if not key and self.source:
            key = resolve_key(self.source)
        return key

    @staticmethod
    def clean(text, key):
        text = _BEARER.sub('[REDACTED]', text)
        return text.replace(key, '[REDACTED]') if key else text

    def clean_args(self, value, key, parents=()):
        # Copy containers: log arguments can be shared with application code.
        # Bound recursion for cyclic or deeply nested diagnostic data.
        if id(value) in parents or len(parents) > 16:
            return '[REDACTED]'
        if isinstance(value, str):
            return self.clean(value, key)
        path = (*parents, id(value))
        if isinstance(value, Mapping):
            return {self.clean_args(k, key, path): self.clean_args(v, key, path)
                    for k, v in value.items()}
        if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray, range)):
            items = [self.clean_args(item, key, path) for item in value]
            return items if isinstance(value, list) else tuple(items)
        text = repr(value)
        return '[REDACTED]' if self.clean(text, key) != text else value

    def filter(self, record):
        key = self.key()
        message = record.getMessage()
        safe = self.clean(message, key)
        if safe != message:
            record.msg, record.args = safe, ()
        elif record.args:
            # A mapping may hold credentials not referenced by the format string.
            record.args = self.clean_args(record.args, key)
        if record.exc_info:
            trace = logging.Formatter().formatException(record.exc_info)
            safe_trace = self.clean(trace, key)
            if safe_trace != trace:
                record.exc_info, record.exc_text = None, safe_trace
        for field, value in vars(record).items():
            if isinstance(value, str):
                vars(record)[field] = self.clean(value, key)
            elif field not in _LOG_FIELDS:
                text = str(value)
                safe = self.clean(text, key)
                if safe != text:
                    vars(record)[field] = safe
        return True


_log = logging.getLogger(__name__)
_redact = _Redact()
_log.addFilter(_redact)


def _install_handler_hooks():
    # Logger.makeRecord attaches extra *after* the record factory. Hook the
    # shared handler methods once, including instances created in the future.
    base_filter = logging.Handler.filter
    base_format = logging.Handler.format

    def filtered(handler, record):
        try:
            _redact.filter(record)
        except Exception:
            return False  # Don't emit an unsanitizable structured record.
        return base_filter(handler, record)

    def formatted(handler, record):
        text = base_format(handler, record)
        return _redact.clean(text, _redact.key())

    logging.Handler.filter = filtered
    logging.Handler.format = formatted


def install_redaction(cfg):
    """Redact the key and bearer tokens in every log record, process-wide.

    A record factory runs when any logger creates a record, so it covers loggers
    and handlers added at any time, including non-propagating ones. It keeps
    references to the key's source, never the value.
    """
    global _base_factory, _handlers_installed
    _redact.source = {name: cfg.get(name) for name in ('api_key_env', 'api_key_file')}
    if not _handlers_installed:
        _install_handler_hooks()
        _handlers_installed = True
    if _base_factory is None:
        _base_factory = logging.getLogRecordFactory()

        def factory(*args, **kwargs):
            record = _base_factory(*args, **kwargs)
            try:
                _redact.filter(record)
            except Exception:
                # Never raise at a logging call site, and never hand unformatted
                # args to Handler.handleError, which prints them.
                record.msg, record.args = '[log record withheld: unformattable]', ()
                record.exc_info = record.exc_text = record.stack_info = None
            return record

        logging.setLogRecordFactory(factory)


_base_factory = None
_handlers_installed = False


def _check(text: str, key: str | None, *, request=False) -> None:
    if key and key in text:
        if request:
            raise RequestContainsKey
        raise ValueError


def resolve_key(cfg: dict) -> str | None:
    name = cfg['api_key_env']
    value = os.environ.get(name, '').strip()
    if value:
        return value
    path = cfg.get('api_key_file')
    if path:
        try:
            for line in Path(path).expanduser().read_text().splitlines():
                field, sep, value = line.strip().partition('=')
                if sep and field == name:
                    value = value.strip().strip("'\"")
                    if value:
                        return value
        except (OSError, ValueError, RuntimeError, TypeError):
            pass
    return None


def _post(endpoint, payload, timeout_s, key):
    # A direct connection neither consults proxy variables nor follows Location.
    if endpoint.scheme == 'https':
        connection = http.client.HTTPSConnection(endpoint.hostname, endpoint.port,
                                                 timeout=timeout_s, context=ssl.create_default_context())
    else:
        connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=timeout_s)
    connection.set_debuglevel(0)  # Never inherit wire dumps from the process.
    headers = {'Content-Type': 'application/json'}
    if key:
        headers['Authorization'] = f'Bearer {key}'
    try:
        path = endpoint.path.rstrip('/') + '/chat/completions'
        connection.request('POST', path, json.dumps(payload).encode(), headers)
        with connection.getresponse() as response:
            if not 200 <= response.status < 300:
                raise _HTTPStatus(response.status)
            data = response.read(_MAX_REPLY_BYTES + 1)
            if len(data) > _MAX_REPLY_BYTES:
                raise ReplyTooLarge
            return json.loads(data)
    finally:
        connection.close()


def chat(cfg: dict, messages: list, timeout_s: float = 180.0, *, transport=None) -> dict:
    """Inject a callable accepting only the JSON payload and timeout, never headers."""
    result = _attempt(cfg, messages, timeout_s, transport)
    if isinstance(result, LLMError):
        # Raise outside the credential-bearing frame, with no upstream traceback.
        raise result
    return result


def _attempt(cfg, messages, timeout_s, transport) -> dict | LLMError:
    host = ''
    error = LLMError
    key = None
    token = _active_key.set(None)
    try:
        key = resolve_key(cfg)
        _active_key.set(key)
        install_redaction(cfg)
        _check(cfg['base_url'], key)
        endpoint = urlsplit(cfg['base_url'])
        if endpoint.scheme not in ('http', 'https'):
            raise UnsupportedScheme
        if (not endpoint.hostname or endpoint.username is not None
                or endpoint.query or endpoint.fragment or not re.fullmatch(r'[\w.:-]+', endpoint.hostname)):
            raise ValueError
        _check(endpoint.hostname, key)
        host = endpoint.hostname
        payload = dict(model=cfg['model'], messages=messages, temperature=0.2,
                       max_tokens=1500, stream=False)
        _check(cfg['model'], key, request=True)
        for message in messages:
            _check(message['content'], key, request=True)
            if _AUTH_HEADER.search(message['content']):
                raise ValueError
        _check(json.dumps(payload), key, request=True)
        body = (transport(payload, timeout_s) if transport is not None
                else _post(endpoint, payload, timeout_s, key))
        reply = body['choices'][0]['message']['content']
        model = body.get('model', cfg['model'])
        if not isinstance(reply, str) or not reply.strip() or not isinstance(model, str):
            raise ValueError
        _check(reply, key)
        _check(model, key)
        return {'reply': reply.strip(), 'model': model}
    except (RequestContainsKey, UnsupportedScheme, ReplyTooLarge) as exc:
        error = type(exc)
        kind = error.__name__
    except _HTTPStatus as exc:
        kind = f'HTTPError {exc.args[0]:d}'
    except Exception as exc:
        # Never propagate provider text, URLs, request objects or exception chains.
        kind = type(exc).__name__ if type(exc).__module__ in (
            'builtins', 'http.client', 'json.decoder', 'socket', 'ssl') else 'LLMError'
    finally:
        _active_key.reset(token)
    diagnostic = f'{kind} {host}'.rstrip()
    if key and key in diagnostic:
        diagnostic = 'LLMError'
    _log.warning('AI analyst error: %s', diagnostic)
    return error(diagnostic)
