"""Real Windows-user DPAPI tests, exclusively with fake keys in tmp_path.

Never remove FRAMEFORGE_DATA/CONFIG_FILE isolation or import user secret files.
No DPAPI mock is used for roundtrip, tampering or invalid decrypted payloads.
2026-11-20 focused validation: 24 passed in 0.30s, exit 0, Windows DPAPI.
Different Windows account/machine decryption and live application restart are
not verified; these tests never load a user's existing encrypted credential.
"""
import os

import pytest

from backend.app import secret_store, settings
from backend.app.p3.ningke import credential


FAKE_KEY = 'qa-dpapi-test-only-not-a-real-credential'


@pytest.fixture
def isolated_store(monkeypatch, tmp_path, offline_boundary):
    assert os.name == 'nt', 'These regressions require real Windows DPAPI'
    config = tmp_path / 'qa-config.env'
    config.write_text('', encoding='utf-8')
    monkeypatch.setenv('FRAMEFORGE_DATA', str(tmp_path))
    monkeypatch.setenv('FRAMEFORGE_CONFIG_FILE', str(config))
    # Register an undo even though load_server_config writes os.environ directly.
    monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', '')
    monkeypatch.delenv('FRAMEFORGE_MINIMAX_API_KEY')
    assert secret_store.key_path() == tmp_path / 'secrets' / 'minimax.dpapi'
    return tmp_path, config


def test_real_dpapi_roundtrip_rotation_and_no_plaintext_files(isolated_store, caplog, capsys):
    root, _ = isolated_store
    assert secret_store.read_minimax_key() == ''
    for value in (FAKE_KEY, 'qa-dpapi-rotation-test-only-二'):
        secret_store.save_minimax_key('  ' + value + '  ')
        encrypted = secret_store.key_path().read_bytes()
        assert encrypted and value.encode('utf-8') not in encrypted
        assert secret_store._crypt(encrypted, decrypt=True).decode('utf-8') == value
        assert secret_store.read_minimax_key() == value
        assert list((root / 'secrets').iterdir()) == [secret_store.key_path()]
    assert FAKE_KEY not in caplog.text
    captured = capsys.readouterr()
    assert FAKE_KEY not in captured.out + captured.err


@pytest.mark.parametrize('damage', ['garbage', 'empty', 'truncated', 'bit-flip', 'oversized'])
def test_corrupt_dpapi_fails_closed_without_populating_environment(isolated_store, damage):
    secret_store.save_minimax_key(FAKE_KEY)
    original = secret_store.key_path().read_bytes()
    damaged = {'garbage': b'not-a-DPAPI-file', 'empty': b'', 'truncated': original[:20],
               'bit-flip': original[:-1] + bytes([original[-1] ^ 1]), 'oversized': b'x' * 65537}[damage]
    secret_store.key_path().write_bytes(damaged)
    with pytest.raises(RuntimeError) as failure:
        settings.load_server_config()
    assert FAKE_KEY not in str(failure.value)
    assert 'FRAMEFORGE_MINIMAX_API_KEY' not in os.environ
    assert secret_store.key_path().read_bytes() == damaged


@pytest.mark.parametrize('value', ['', '{{qa-placeholder}}', 'qa key with spaces', 'qa\nnewline', 'x' * 8193])
def test_invalid_input_never_replaces_existing_protected_key(isolated_store, value):
    secret_store.save_minimax_key(FAKE_KEY)
    before = secret_store.key_path().read_bytes()
    with pytest.raises(ValueError):
        secret_store.save_minimax_key(value)
    assert secret_store.key_path().read_bytes() == before
    assert secret_store.read_minimax_key() == FAKE_KEY


@pytest.mark.parametrize('plaintext', [b'', b'{{qa-placeholder}}', b'qa spaced key', b'qa\nkey', b'\xff'])
def test_valid_dpapi_envelope_with_invalid_plaintext_is_rejected(isolated_store, plaintext):
    path = secret_store.key_path()
    path.parent.mkdir()
    path.write_bytes(secret_store._crypt(plaintext))
    with pytest.raises((RuntimeError, UnicodeDecodeError)):
        settings.load_server_config()
    assert 'FRAMEFORGE_MINIMAX_API_KEY' not in os.environ


def test_unset_environment_loads_protected_key_and_supports_fresh_reload(isolated_store, monkeypatch):
    secret_store.save_minimax_key(FAKE_KEY)
    settings.load_server_config()
    assert credential() == FAKE_KEY
    secret_store.save_minimax_key('qa-dpapi-new-process-test-only')
    monkeypatch.delenv('FRAMEFORGE_MINIMAX_API_KEY')
    settings.load_server_config()
    assert credential() == 'qa-dpapi-new-process-test-only'


@pytest.mark.parametrize('environment', ['qa-explicit-env-test-only', '', '   '])
def test_explicit_environment_precedes_dotenv_and_dpapi_without_reading_store(isolated_store, monkeypatch, environment):
    _, config = isolated_store
    config.write_text('FRAMEFORGE_MINIMAX_API_KEY=qa-dotenv-test-only\n', encoding='utf-8')
    secret_store.save_minimax_key(FAKE_KEY)
    monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', environment)

    def forbidden_read():
        pytest.fail('Explicit environment, including empty, must not touch DPAPI')

    monkeypatch.setattr(secret_store, 'read_minimax_key', forbidden_read)
    settings.load_server_config()
    assert os.environ['FRAMEFORGE_MINIMAX_API_KEY'] == environment
    assert credential() == environment.strip()


@pytest.mark.parametrize('value', ['qa-dotenv-test-only', ''])
def test_dotenv_explicit_value_precedes_dpapi_and_empty_disables(isolated_store, monkeypatch, value):
    _, config = isolated_store
    config.write_text('FRAMEFORGE_MINIMAX_API_KEY=' + value + '\n', encoding='utf-8')

    def forbidden_read():
        pytest.fail('Explicit dotenv configuration must not fall through to DPAPI')

    monkeypatch.setattr(secret_store, 'read_minimax_key', forbidden_read)
    settings.load_server_config()
    assert os.environ['FRAMEFORGE_MINIMAX_API_KEY'] == value
    assert credential() == value


def test_missing_store_and_configuration_leave_model_disabled(isolated_store):
    settings.load_server_config()
    assert 'FRAMEFORGE_MINIMAX_API_KEY' not in os.environ
    assert credential() == ''
    assert not secret_store.key_path().exists()


def test_failed_atomic_replace_preserves_previous_key_and_cleans_temp_file(isolated_store, monkeypatch):
    secret_store.save_minimax_key(FAKE_KEY)
    before = secret_store.key_path().read_bytes()

    def fail_replace(source, destination):
        raise OSError('qa-injected-file-replacement-failure')

    with monkeypatch.context() as fault:
        fault.setattr(secret_store.os, 'replace', fail_replace)
        with pytest.raises(OSError):
            secret_store.save_minimax_key('qa-replacement-test-only')
    assert secret_store.key_path().read_bytes() == before
    assert secret_store.read_minimax_key() == FAKE_KEY
    assert not list(secret_store.key_path().parent.glob('*.tmp'))
