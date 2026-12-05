from unittest.mock import patch

import pytest

from hope_payment_gateway.libs.ftp_export import FTPExportClient, FTPExportConfiguration


@pytest.fixture
def mock_sftp_client():
    with patch("paramiko.Transport"), patch("paramiko.SFTPClient") as mock_sftp:
        sftp_instance = mock_sftp.from_transport.return_value
        yield sftp_instance


@pytest.fixture
def ftp_export_client(mock_sftp_client):
    return FTPExportClient(FTPExportConfiguration(host="host", username="user", password="pass"))


def test_disconnect(ftp_export_client, mock_sftp_client):
    ftp_export_client.disconnect()

    mock_sftp_client.close.assert_called_once()


def test_upload_sftp(ftp_export_client, mock_sftp_client):
    remote_path = ftp_export_client.upload("test.txt", "test content", remote_folder="/uploads")

    assert remote_path == "/uploads/test.txt"
    stream = mock_sftp_client.putfo.call_args.args[0]
    assert stream.getvalue() == b"test content"
    assert mock_sftp_client.putfo.call_args.args[1] == remote_path


def test_upload_uses_configured_path(mock_sftp_client):
    client = FTPExportClient(FTPExportConfiguration(host="host", username="user", password="pass", path="/configured"))

    remote_path = client.upload("test.txt", b"bytes")

    assert remote_path == "/configured/test.txt"
    assert mock_sftp_client.putfo.call_args.args[0].getvalue() == b"bytes"


def test_upload_without_folder(mock_sftp_client):
    client = FTPExportClient(FTPExportConfiguration(host="host", username="user", password="pass", path=""))

    remote_path = client.upload("test.txt", b"bytes")

    assert remote_path == "test.txt"


def test_upload_to_root(mock_sftp_client):
    client = FTPExportClient(FTPExportConfiguration(host="host", username="user", password="pass"))

    remote_path = client.upload("test.txt", b"bytes", remote_folder="/")

    assert remote_path == "/test.txt"


def test_upload_strips_trailing_slash(mock_sftp_client):
    client = FTPExportClient(FTPExportConfiguration(host="host", username="user", password="pass"))

    remote_path = client.upload("test.txt", b"bytes", remote_folder="/uploads/")

    assert remote_path == "/uploads/test.txt"


def test_upload_ftp():
    configuration = FTPExportConfiguration(
        host="host",
        username="user",
        password="pass",
        protocol="ftp",
        path="/uploads",
    )
    with patch("hope_payment_gateway.libs.ftp_export.ftplib.FTP") as ftp_cls:
        client = FTPExportClient(configuration)
        remote_path = client.upload("test.txt", "test content")

    ftp_cls.return_value.connect.assert_called_once_with("host", 22)
    ftp_cls.return_value.login.assert_called_once_with("user", "pass")
    ftp_cls.return_value.storbinary.assert_called_once()
    assert ftp_cls.return_value.storbinary.call_args.args[0] == "STOR /uploads/test.txt"
    assert remote_path == "/uploads/test.txt"


def test_disconnect_ftp():
    with patch("hope_payment_gateway.libs.ftp_export.ftplib.FTP") as ftp_cls:
        client = FTPExportClient(FTPExportConfiguration(host="host", username="user", password="pass", protocol="ftp"))
        client.disconnect()

    assert client.transport is None
    ftp_cls.return_value.close.assert_called_once()


def test_unsupported_protocol():
    with pytest.raises(ValueError, match="Unsupported FTP protocol"):
        FTPExportClient(FTPExportConfiguration(host="host", protocol="scp"))


def test_configuration_from_mapping():
    configuration = FTPExportConfiguration.from_mapping(
        {"url": "custom-host", "port": "2222", "username": "custom-user", "password": "custom-pass"}
    )

    assert configuration.host == "custom-host"
    assert configuration.port == 2222
    assert configuration.username == "custom-user"
    assert configuration.password == "custom-pass"
    assert configuration.protocol == "sftp"


def test_configuration_does_not_use_western_union_settings(settings):
    settings.FTP_WESTERN_UNION_SERVER = "wu-host"
    settings.FTP_WESTERN_UNION_PORT = 2222
    settings.FTP_WESTERN_UNION_USERNAME = "wu-user"
    settings.FTP_WESTERN_UNION_PASSWORD = "wu-pass"

    configuration = FTPExportConfiguration.from_mapping()

    assert configuration.host == ""
    assert configuration.port == 22
    assert configuration.username == ""
    assert configuration.password == ""


def test_configuration_password_env(settings):
    settings.FTP_EXAMPLE_PASSWORD = "env-secret"

    configuration = FTPExportConfiguration.from_mapping(
        {"host": "host", "username": "user", "password_env": "FTP_EXAMPLE_PASSWORD"}
    )

    assert configuration.password == "env-secret"


def test_configuration_literal_password_wins(settings):
    settings.FTP_EXAMPLE_PASSWORD = "env-secret"

    configuration = FTPExportConfiguration.from_mapping({"password": "literal", "password_env": "FTP_EXAMPLE_PASSWORD"})

    assert configuration.password == "literal"


def test_configuration_missing_password_env_is_empty(settings):
    settings.FTP_WESTERN_UNION_PASSWORD = "wu-secret"

    configuration = FTPExportConfiguration.from_mapping(
        {"host": "host", "username": "user", "password_env": "MISSING_FTP_PASSWORD"}
    )

    assert configuration.password == ""
