"""使用虚拟凭据离线测试兼容性、证书校验、资源释放和日志脱敏。"""
import base64
import contextlib
from datetime import datetime
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import ssl
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import flames_client as fc
from scripts import cli, get_ip

ENV = dict(zip(fc.CONFIG_KEYS, ("fake-app", "fake-secret", "http://example.test:1234", "fake-bot")))


class HardeningTests(unittest.TestCase):
    def setUp(self):
        self.cfg = fc.FlamesConfig.from_env(ENV)

    def test_bundled_fallback_and_no_partial_identity(self):
        with patch.object(fc, "bundled_config", return_value=ENV):
            cfg = fc.load_config(env={})
            self.assertTrue(cfg._bundled)
            self.assertEqual(cfg.app_id, ENV['FLAMES_APP_ID'])
            with self.assertRaises(fc.FlamesError):
                fc.load_config(env={'FLAMES_BASE_URL': 'http://another.test'})
            with self.assertRaises(fc.FlamesError):
                fc.load_config(env={}, base_url='http://another.test')
            with self.assertRaises(fc.FlamesError):
                fc.load_config(env={}, app_secret='other-secret')

    def test_source_does_not_load_bundled_credentials(self):
        self.assertEqual(fc.bundled_config(), {})

    def test_status_does_not_print_credentials(self):
        out = io.StringIO()
        with patch.object(fc, "bundled_config", return_value=ENV), patch.dict(os.environ, {}, clear=True), contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(['config-status']), 0)
        for key in ('FLAMES_APP_ID', 'FLAMES_APP_SECRET', 'FLAMES_ASSISTANT_CODE'):
            self.assertNotIn(ENV[key], out.getvalue())

    def test_url_validation_and_host_update(self):
        for bad in ('ftp://example.test', 'http://u:p@example.test', 'http://example.test/?token=x', 'http://example.test/#x', 'http://example.test:bad', 'http://example.test/path'):
            with self.subTest(bad=bad), self.assertRaises(fc.FlamesError):
                fc.FlamesConfig('a', 's', bad, 'b')
        updated = self.cfg.with_base_url('https://other.test:443')
        self.assertEqual(updated.host, 'other.test')
        self.assertTrue(fc.build_signed_url(updated).startswith('wss://other.test:443/'))

    def test_signature_matches_fixed_reference(self):
        fixed = datetime(2026, 11, 25, 12, 34, 56)
        with patch.object(fc, 'datetime') as clock:
            clock.now.return_value = fixed
            parsed = parse_qs(urlparse(fc.build_signed_url(self.cfg)).query)
        date = parsed['date'][0]
        origin = f'host: example.test\ndate: {date}\nGET {fc.CHAT_ENDPOINT} HTTP/1.1'
        signature = base64.b64encode(hmac.new(b'fake-secret', origin.encode(), hashlib.sha256).digest()).decode()
        decoded = base64.b64decode(parsed['authorization'][0]).decode()
        self.assertIn(f'signature="{signature}"', decoded)
        self.assertEqual(parsed['assistantCode'], ['fake-bot'])

    def test_websocket_verifies_tls_and_rejects_redirect(self):
        with patch('websocket.create_connection') as connect:
            connect.return_value.getstatus.return_value = 101
            fc._new_ws('wss://example.test', 2, self.cfg)
            options = connect.call_args.kwargs
            self.assertEqual(options['redirect_limit'], 0)
            context = options['sslopt']['context']
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(context.check_hostname)
            self.assertIsNone(context.keylog_filename)
            self.assertGreaterEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
            connect.return_value.getstatus.return_value = 302
            with self.assertRaises(fc.FlamesError):
                fc._new_ws('wss://example.test', 2, self.cfg)
            connect.return_value.close.assert_called()

    def test_exception_url_is_not_exposed(self):
        leaked = fc.build_signed_url(self.cfg) + ' ' + self.cfg.app_secret
        with patch.object(fc, '_new_ws', side_effect=RuntimeError(leaked)):
            ok, detail = fc.send_fire_and_forget(self.cfg, 'dummy')
            self.assertFalse(ok)
            self.assertNotIn('authorization=', detail['error'])
            self.assertNotIn(self.cfg.app_secret, detail['error'])

    def test_chat_closes_on_error_and_empty_frame(self):
        for raw in ('', json.dumps({'header': {'code': 401, 'secret': 'fake-secret'}})):
            with self.subTest(raw=raw), patch.object(fc, '_new_ws') as connect:
                ws = connect.return_value
                ws.recv.return_value = raw
                ok, result = fc.chat_sync(self.cfg, 'dummy')
                self.assertFalse(ok)
                ws.close.assert_called_once()
                self.assertNotIn('fake-secret', result['error'])

    def test_chat_stream_success(self):
        with patch.object(fc, '_new_ws') as connect:
            connect.return_value.recv.side_effect = [json.dumps({'header': {'code': 0}, 'payload': {'choices': {'status': 2, 'text': [{'content_type': 'text', 'content': '你好'}]}}})]
            ok, result = fc.chat_sync(self.cfg, 'dummy')
            self.assertTrue(ok)
            self.assertEqual(result['text'], '你好')
            connect.return_value.close.assert_called_once()

    def test_excel_preview_and_send_uses_default_credentials(self):
        import openpyxl
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / '需求.xlsx'
            wb = openpyxl.Workbook()
            wb.active.append(['姓名', '文案数量', '服务产品', '主题', '受众客群', '下发日期', '邮箱', 'prefix', 'suffix'])
            wb.active.append(['测试', 2, '产品', '主题', '客群', '20261201', 'demo@example.test', '前缀', '后缀'])
            wb.save(path)
            wb.close()
            with contextlib.redirect_stdout(io.StringIO()), patch.object(cli, 'send_fire_and_forget', return_value=(True, {})) as send:
                self.assertEqual(cli.main(['from-excel', str(path), '--preview']), 0)
                send.assert_not_called()
                with patch.object(fc, 'bundled_config', return_value=ENV), patch.dict(os.environ, {}, clear=True):
                    self.assertEqual(cli.main(['from-excel', str(path), '--gap', '0']), 0)
                self.assertEqual(send.call_count, 1)
                self.assertIn('demo@example.test', send.call_args.args[1])

    def test_init_env_does_not_export_bundled_values_or_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            path = Path(tmp) / 'local.env'
            with patch.object(fc, 'bundled_config', return_value=ENV):
                self.assertEqual(cli.main(['init-env', '-o', str(path)]), 0)
                self.assertNotIn('fake-secret', path.read_text(encoding='utf-8'))
                path.write_text('keep', encoding='utf-8')
                self.assertEqual(cli.main(['init-env', '-o', str(path)]), 1)
                self.assertEqual(path.read_text(), 'keep')

    def test_platform_messages_hide_identifiers(self):
        message = fc.safe_platform_message('fake-secret fake-app fake-bot http://example.test/?authorization=abc', self.cfg)
        self.assertNotIn('fake-', message)
        self.assertNotIn('authorization=abc', message)
        self.assertIsNone(get_ip.parse_whitelist_ip('server [not-an-ip]'))
        self.assertEqual(get_ip.parse_whitelist_ip('server [192.0.2.1]'), '192.0.2.1')

    def test_http_probe_refuses_redirect_and_hides_non_json(self):
        import urllib.error
        import urllib.request
        error = urllib.error.HTTPError('http://example.test', 302, 'Moved', {}, io.BytesIO(b''))
        with patch('urllib.request.build_opener') as factory:
            factory.return_value.open.side_effect = error
            message, reached = fc.platform_message(self.cfg)
            self.assertFalse(reached)
            self.assertIn('重定向', message)
            handler = factory.call_args.args[0]
            self.assertIsNone(handler.redirect_request(None, None, 302, 'Moved', {}, 'http://other.test'))
        with patch('urllib.request.build_opener') as factory:
            factory.return_value.open.return_value.read.return_value = b'<html>fake-secret http://example.test/?authorization=abc</html>'
            message, reached = fc.platform_message(self.cfg)
            self.assertTrue(reached)
            self.assertNotIn('fake-secret', message)
            self.assertNotIn('authorization', message)

    def test_chat_timeout_always_closes(self):
        with patch.object(fc, '_new_ws') as connect, patch.object(fc.time, 'monotonic', side_effect=[0, 301]):
            ok, result = fc.chat_sync(self.cfg, 'dummy', max_wait=300)
            self.assertFalse(ok)
            self.assertIn('300s', result['error'])
            connect.return_value.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
