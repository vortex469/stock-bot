"""F1: no provider access. Only synthetic inputs and loopback HTTP."""
import http.client
import io
import json
import logging
import ssl
import subprocess
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread, current_thread

import pytest

from fixtures.llm import FakeTransport
from stocklens import config
from stocklens.web import analyst

SENTINEL = 'placeholder-only-sentinel'
GOOD = {'choices': [{'message': {'content': ' answer '}}]}


@pytest.fixture
def cfg(monkeypatch, tmp_path):
    settings = dict(base_url='http://127.0.0.1:1/v1', model='fixture',
                    api_key_env='TEST_LLM_PLACEHOLDER', api_key_file=str(tmp_path / 'input.env'))
    monkeypatch.setenv(settings['api_key_env'], SENTINEL)
    monkeypatch.setattr(analyst, 'strata_config', lambda: settings)
    return settings


def test_chat_boundary(cfg, monkeypatch):
    monkeypatch.setenv('UNRELATED_TEST_INPUT', 'private-placeholder')
    fake = FakeTransport(GOOD)
    result = analyst.chat('Describe TEST', {'symbol': 'TEST'}, transport=fake)
    assert result == {'reply': 'answer', 'model': 'fixture'}
    (payload, timeout), = fake.requests
    assert timeout == 180
    assert payload == dict(model='fixture', temperature=0.2, max_tokens=1500, stream=False,
                           messages=[{'role': 'system', 'content': analyst.SYSTEM_PROMPT},
                                     {'role': 'user', 'content': 'CONTEXT (deterministic engine output — the only permitted source of numbers):\n{"symbol": "TEST"}\n\nQUESTION:\nDescribe TEST'}])
    for forbidden in (SENTINEL, 'Bearer', 'Authorization', 'private-placeholder',
                      cfg['api_key_env'], cfg['api_key_file'], cfg['base_url']):
        assert forbidden not in repr(fake.requests)
    assert SENTINEL not in repr(cfg)


@pytest.fixture(scope='module')
def test_identity(tmp_path_factory):
    # Ephemeral loopback fixture only; nothing installed into a trust store.
    root = tmp_path_factory.mktemp('loopback')
    cert, key = root / 'fixture.crt', root / 'fixture.pem'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                    '-days', '1', '-subj', '/CN=localhost', '-addext',
                    'subjectAltName=DNS:localhost', '-keyout', key, '-out', cert],
                   check=True, capture_output=True)
    return cert, key


@pytest.fixture
def server(cfg, request, monkeypatch):
    finished = Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
            auth = self.headers.get('Authorization')
            # Retain only the authentication check, not the header.
            del self.headers['Authorization']
            self.server.calls.append((self.path, dict(self.headers), body,
                                      auth == self.server.expected))
            if self.server.stall:
                finished.wait(2)
                return
            self.send_response(self.server.status)
            if self.server.location:
                self.send_header('Location', self.server.location)
            self.end_headers()
            self.wfile.write(self.server.body)

        do_GET = do_POST

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as http:
        http.calls = []
        http.expected = f'Bearer {SENTINEL}'
        http.stall = False
        http.status = 200
        http.location = None
        http.body = json.dumps(GOOD).encode()
        cfg['base_url'] = f'http://127.0.0.1:{http.server_port}/v1'
        if getattr(request, 'param', 'http') == 'https':
            cert, key = request.getfixturevalue('test_identity')
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            http.socket = context.wrap_socket(http.socket, server_side=True)
            monkeypatch.setenv('SSL_CERT_FILE', str(cert))
            cfg['base_url'] = f'https://localhost:{http.server_port}/v1'
        thread = Thread(target=http.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield http
        finally:
            finished.set()
            http.shutdown()
            thread.join()


def test_wire_and_rotation(cfg, server, monkeypatch, tmp_path):
    monkeypatch.setenv('http_proxy', 'http://127.0.0.1:1')
    monkeypatch.setenv('no_proxy', '')
    (tmp_path / 'input.env').write_text('TEST_LLM_PLACEHOLDER="file-placeholder"')
    for expected in (SENTINEL, 'rotated-placeholder', 'file-placeholder', None):
        if expected == 'rotated-placeholder':
            monkeypatch.setenv(cfg['api_key_env'], expected)
        elif expected == 'file-placeholder':
            monkeypatch.delenv(cfg['api_key_env'])
        elif expected is None:
            cfg['api_key_file'] = str(tmp_path)  # unreadable as a file
        server.expected = f'Bearer {expected}' if expected else None
        assert analyst.chat('question', {})['reply'] == 'answer'
        path, headers, body, authenticated = server.calls[-1]
        assert path == '/v1/chat/completions' and authenticated
        assert headers['Content-Type'] == 'application/json'
        assert json.loads(body)['model'] == 'fixture'
        if expected:
            assert expected not in repr(server.calls)
    assert len(server.calls) == 4


@pytest.fixture(autouse=True)
def no_leaks(caplog, capsys):
    roots = (config.DATA_DIR, config.REPORT_DIR, config.CHART_DIR)

    def files():
        return {path: path.read_bytes() for root in roots for path in root.rglob('*') if path.is_file()}

    before = files()
    yield
    assert files() == before
    captured = repr([vars(r) for r in caplog.get_records('call')]) + repr(capsys.readouterr())
    for forbidden in (SENTINEL, 'Bearer', 'private-detail', 'other-placeholder'):
        assert forbidden not in captured


@pytest.mark.parametrize('server', ['https'], indirect=True)
def test_verified_https(cfg, server, monkeypatch):
    monkeypatch.setenv('https_proxy', 'http://127.0.0.1:1')
    assert analyst.chat('question', {})['reply'] == 'answer'
    assert server.calls[0][-1]
    with monkeypatch.context() as m:
        m.delenv('SSL_CERT_FILE')
        with pytest.raises(analyst.AnalystError, match='SSLCertVerificationError'):
            analyst.chat('question', {})
    cfg['base_url'] = cfg['base_url'].replace('localhost', '127.0.0.1')
    with pytest.raises(analyst.AnalystError, match='SSLCertVerificationError'):
        analyst.chat('question', {})
    assert len(server.calls) == 1


@pytest.mark.parametrize('server', ['http', 'https'], indirect=True)
@pytest.mark.parametrize('status', [301, 302, 303, 307, 308, 400, 401, 403, 429, 500])
def test_http_refusal(server, cfg, status):
    server.status = status
    server.body = f'private-detail Bearer {SENTINEL}'.encode()
    if status < 400:
        server.location = cfg['base_url'] + '/redirected'
    with pytest.raises(analyst.AnalystError) as caught:
        analyst.chat('question', {})
    host = 'localhost' if cfg['base_url'].startswith('https:') else '127.0.0.1'
    assert str(caught.value) == f'HTTPError {status} {host}'
    assert len(server.calls) == 1


@pytest.mark.parametrize('server', ['http', 'https'], indirect=True)
def test_reply_limit(server, monkeypatch):
    # No Content-Length: enforce the limit on bytes actually read.
    server.body = server.body.ljust(2 * 1024 * 1024)
    assert analyst.chat('question', {})['reply'] == 'answer'
    server.body += b' '
    monkeypatch.setattr(json, 'loads', lambda *_: pytest.fail('oversized reply parsed'))
    with pytest.raises(analyst.AnalystError, match='^ReplyTooLarge '):
        analyst.chat('question', {})


def test_cross_host_redirect(server):
    server.status = 307
    server.location = f'http://user:{SENTINEL}@localhost:{server.server_port}/redirected'
    with pytest.raises(analyst.AnalystError, match='^HTTPError 307 127.0.0.1$'):
        analyst.chat('question', {})
    assert len(server.calls) == 1


@pytest.mark.parametrize('stall,kind', [(True, 'TimeoutError'), (False, 'JSONDecodeError')])
def test_wire_failure(server, stall, kind):
    server.stall = stall
    server.body = f'private-detail {SENTINEL}'.encode()
    with pytest.raises(analyst.AnalystError) as caught:
        analyst.chat('question', {}, timeout_s=0.2)
    assert str(caught.value) == f'{kind} 127.0.0.1'
    assert caught.value.__context__ is None
    assert len(server.calls) == 1


@pytest.mark.parametrize('error', [ConnectionRefusedError, OSError, TimeoutError, RuntimeError])
def test_untrusted_exception(cfg, error):
    fake = FakeTransport(error(f'http://user:{SENTINEL}@host/private-detail Bearer other-placeholder'))
    with pytest.raises(analyst.AnalystError) as caught:
        analyst.chat('question', {}, transport=fake)
    assert str(caught.value) == f'{error.__name__} 127.0.0.1'
    assert caught.value.__context__ is caught.value.__cause__ is None
    assert SENTINEL not in ''.join(traceback.format_exception(caught.value))


@pytest.mark.parametrize('body', [{}, {'choices': []}, None, dict(GOOD, model=SENTINEL),
                                  *[{'choices': [{'message': {'content': v}}]}
                                    for v in ('', '  ', 1, None, SENTINEL)]])
def test_bad_response(cfg, body):
    with pytest.raises(analyst.AnalystError) as caught:
        analyst.chat('question', {}, transport=FakeTransport(body))
    assert SENTINEL not in repr(caught.value)


@pytest.mark.parametrize('text', [SENTINEL, 'Authorization: Bearer other-placeholder',
                                  'note\naUtHoRiZaTiOn: Basic other-placeholder'])
def test_contamination(cfg, text):
    fake = FakeTransport(GOOD)
    with pytest.raises(analyst.AnalystError):
        analyst.chat('question', {'headline': text}, transport=fake)
    assert not fake.requests


def test_unsafe_endpoint(cfg):
    cfg['base_url'] = f'http://user:{SENTINEL}@127.0.0.1/private-detail'
    fake = FakeTransport(GOOD)
    with pytest.raises(analyst.AnalystError) as caught:
        analyst.chat('question', {}, transport=fake)
    assert not fake.requests
    assert SENTINEL not in str(caught.value)


def test_log_filter(cfg, caplog):
    def noisy(payload, timeout):
        logger = logging.getLogger('stocklens.llm')
        logger.warning(SENTINEL)
        logger.warning('value=%s bEaReR %s', SENTINEL, 'other-placeholder')
        try:
            raise OSError(SENTINEL)
        except OSError:
            logger.exception('failed Bearer other-placeholder')
        return GOOD

    analyst.chat('question', {}, transport=noisy)
    assert len(caplog.records) == 3
    for record in caplog.records:
        assert '[REDACTED]' in record.getMessage()
        assert not record.args and not record.exc_info


def test_app_log_handlers(cfg, caplog):
    logger = logging.getLogger('unrelated.component')

    def noisy(payload, timeout):
        logger.warning('credential %s', SENTINEL)
        logger.warning('Authorization: Bearer other-placeholder')
        logging.getLogger('stocklens.web.app').warning('normal', extra={'unit': 'USD'})
        return GOOD

    analyst.chat('question', {}, transport=noisy)
    logger.warning('after %s', SENTINEL)
    assert 'credential [REDACTED]' in caplog.text
    assert 'Authorization: [REDACTED]' in caplog.text
    assert 'after [REDACTED]' in caplog.text
    assert caplog.records[2].unit == 'USD'


def test_isolated_log_handler(cfg, monkeypatch):
    stream = io.StringIO()
    logger = logging.getLogger('isolated.deep.component')
    monkeypatch.setattr(logger, 'propagate', False)
    monkeypatch.setattr(logger, 'handlers', [logging.StreamHandler(stream)])
    analyst.chat('question', {}, transport=FakeTransport(GOOD))
    logger.warning('value=%s', SENTINEL)
    assert stream.getvalue() == 'value=[REDACTED]\n'


# Capture the unwrapped methods at collection, before tests start the dashboard.
_HANDLER_FILTER = logging.Handler.filter
_HANDLER_FORMAT = logging.Handler.format


@pytest.fixture
def fresh_factory(monkeypatch):
    # Start from a process where redaction has never been installed.
    from stocklens import llm
    original = logging.getLogRecordFactory()
    monkeypatch.setattr(llm, '_base_factory', None)
    monkeypatch.setattr(llm, '_handlers_installed', False)
    monkeypatch.setattr(logging.Handler, 'filter', _HANDLER_FILTER)
    monkeypatch.setattr(logging.Handler, 'format', _HANDLER_FORMAT)
    monkeypatch.setattr(llm._redact, 'source', None)
    logging.setLogRecordFactory(logging.LogRecord)
    try:
        yield
    finally:
        logging.setLogRecordFactory(original)


def _isolated_logger(name, monkeypatch):
    stream = io.StringIO()
    logger = logging.getLogger(name)
    monkeypatch.setattr(logger, 'propagate', False)
    monkeypatch.setattr(logger, 'handlers', [logging.StreamHandler(stream)])
    return logger, stream


def test_redaction_before_first_call(cfg, fresh_factory, monkeypatch):
    # S3: the app installs redaction at startup, before any AI call is made.
    from stocklens import llm
    from stocklens.web.app import create_app
    assert not llm._handlers_installed
    before = logging.Handler.filter, logging.Handler.format
    create_app()
    assert logging.Handler.filter is not before[0]
    assert logging.Handler.format is not before[1]
    assert logging.getLogRecordFactory() is not logging.LogRecord
    logger, stream = _isolated_logger('unrelated.startup', monkeypatch)
    logger.warning('config key=%s', SENTINEL)
    logger.warning('Authorization: Bearer other-placeholder')
    assert stream.getvalue() == 'config key=[REDACTED]\nAuthorization: [REDACTED]\n'


def test_redaction_handler_added_later(cfg, fresh_factory, monkeypatch):
    analyst.chat('question', {}, transport=FakeTransport(GOOD))
    # Logger and handler both created after the last call.
    logger, stream = _isolated_logger('unrelated.later.component', monkeypatch)
    try:
        raise OSError(SENTINEL)
    except OSError:
        logger.exception('extra %s', SENTINEL, extra={'detail': SENTINEL})
    assert SENTINEL not in stream.getvalue()
    assert 'extra [REDACTED]' in stream.getvalue()


def test_redaction_bad_format(cfg, fresh_factory, monkeypatch, capsys):
    from stocklens import llm
    llm.install_redaction(cfg)
    logger, stream = _isolated_logger('unrelated.bad.format', monkeypatch)
    logger.warning('%d %s', SENTINEL)  # must not raise at the call site
    out = stream.getvalue() + capsys.readouterr().err
    assert SENTINEL not in out and 'withheld' in out


@pytest.mark.parametrize('detail,broken', [
    (SENTINEL, False), ('Authorization: Bearer other-placeholder', False), (SENTINEL, True),
])
def test_handler_extra_redaction(cfg, fresh_factory, monkeypatch, capsys, detail, broken):
    from stocklens.web.app import create_app

    create_app()
    logger, stream = _isolated_logger('unrelated.structured', monkeypatch)
    handler = logger.handlers[0]
    handler.setFormatter(logging.Formatter('%(message)s | %(detail)s | %(threadName)s'))
    seen = []
    original = handler.emit

    def emit(record):
        seen.append((record.detail, record.threadName))
        original(record)

    monkeypatch.setattr(handler, 'emit', emit)
    monkeypatch.setattr(current_thread(), 'name', SENTINEL)
    if broken:
        logger.warning('%d %s', SENTINEL, extra={'detail': detail})
    else:
        logger.warning('note', extra={'detail': detail})
    output = stream.getvalue() + capsys.readouterr().err
    assert 'withheld' in output if broken else 'note' in output
    assert output.count('[REDACTED]') == 2
    assert len(seen) == 1
    for forbidden in (SENTINEL, 'other-placeholder'):
        assert forbidden not in output + repr(seen)


def test_handler_redacts_formatter_output(cfg, fresh_factory, monkeypatch):
    from stocklens import llm

    logger, stream = _isolated_logger('unrelated.formatter', monkeypatch)
    logger.handlers[0].setFormatter(logging.Formatter(
        '%(message)s | %(detail)s | Authorization: Bearer other-placeholder'))
    llm.install_redaction(cfg)
    llm.install_redaction(cfg)
    logger.warning('note', extra={'detail': 'USD'})
    output = stream.getvalue()
    assert 'note | USD' in output and '[REDACTED]' in output
    assert 'other-placeholder' not in output


def test_unused_mapping_args(cfg, fresh_factory, monkeypatch):
    from stocklens import llm

    llm.install_redaction(cfg)
    logger, stream = _isolated_logger('unrelated.mapping', monkeypatch)
    seen = []

    class InspectArgs(logging.Formatter):
        def format(self, record):
            seen.append(record.args)
            return super().format(record)

    logger.handlers[0].setFormatter(InspectArgs('%(message)s | %(args)s'))
    args = {'status': 'ok', 'unused': SENTINEL,
            'nested': [42, ({'header': 'Authorization: Bearer other-placeholder'}, SENTINEL)]}
    logger.warning('%(status)s', args)
    assert stream.getvalue().startswith('ok | ')
    assert stream.getvalue().count('[REDACTED]') == 3
    assert seen[0]['unused'] == '[REDACTED]'
    assert seen[0]['nested'][0] == 42
    assert seen[0]['nested'][1][1] == '[REDACTED]'
    assert args['unused'] == SENTINEL and args['nested'][1][1] == SENTINEL
    for forbidden in (SENTINEL, 'other-placeholder'):
        assert forbidden not in stream.getvalue() + repr(seen)


def test_recursive_log_args(cfg, fresh_factory, monkeypatch):
    from stocklens import llm

    llm.install_redaction(cfg)
    logger, stream = _isolated_logger('unrelated.recursive', monkeypatch)
    logger.handlers[0].setFormatter(logging.Formatter('%(message)s | %(args)s'))
    args = {'status': 'ok', 'unused': SENTINEL}
    args['cycle'] = args
    logger.warning('%(status)s', args)
    assert stream.getvalue().count('cycle') == 1
    assert SENTINEL not in stream.getvalue()


def test_host_normalisation(cfg):
    cfg['base_url'] = 'http://' + SENTINEL.upper() + '/v1'
    with pytest.raises(analyst.AnalystError) as caught:
        analyst.chat('question', {}, transport=FakeTransport(GOOD))
    assert SENTINEL not in str(caught.value)


def test_wire_debug(server, monkeypatch, capsys):
    monkeypatch.setattr(http.client.HTTPConnection, 'debuglevel', 1)
    analyst.chat('question', {})
    assert not capsys.readouterr().out


def test_extra_fields_and_error_class(cfg, caplog):
    def noisy(payload, timeout):
        logging.getLogger('stocklens.llm').warning('note', extra={'detail': {'raw': SENTINEL}})
        raise type(SENTINEL, (Exception,), {})()

    with pytest.raises(analyst.AnalystError) as caught:
        analyst.chat('question', {}, transport=noisy)
    assert SENTINEL not in str(caught.value)
    assert SENTINEL not in repr(vars(caplog.records[0]))
