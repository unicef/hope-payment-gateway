from __future__ import annotations

import ftplib
import io
import logging
from dataclasses import dataclass
from typing import Any

import paramiko
from django.conf import settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FTPExportConfiguration:
    """Connection settings for an export FTP/SFTP destination.

    Values come from the retrieved export configuration. The Western Union
    FTP settings are intentionally not used here: they belong to the separate
    Western Union FTP service exposed by the FTP viewset.
    """

    host: str = ""
    username: str = ""
    password: str = ""
    port: int = 22
    protocol: str = "sftp"
    path: str = "."

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any] | None = None) -> FTPExportConfiguration:
        """Build a configuration from the retrieved export configuration.

        A literal ``password`` is supported for backward compatibility, but
        ``password_env`` is preferred: it names a Django setting (usually loaded
        from an environment variable) that holds the secret, keeping it out of
        the database and the admin.
        """
        mapping = mapping or {}
        password = mapping.get("password")
        if not password:
            password_env = mapping.get("password_env")
            if password_env:
                password = getattr(settings, str(password_env), "")
        return cls(
            host=str(mapping.get("host") or mapping.get("url") or ""),
            port=int(mapping.get("port") or 22),
            username=str(mapping.get("username") or ""),
            password=str(password or ""),
            protocol=str(mapping.get("protocol") or "sftp").lower(),
            path=str(mapping.get("path") or "."),
        )


class FTPExportClient:
    """FTP/SFTP client used to upload payment instruction exports."""

    client: Any = None
    transport: paramiko.Transport | None = None

    def __init__(self, configuration: FTPExportConfiguration) -> None:
        self.configuration = configuration
        if configuration.protocol == "sftp":
            self.transport = paramiko.Transport((configuration.host, configuration.port))
            self.transport.connect(
                username=configuration.username,
                password=configuration.password,
            )
            self.client = paramiko.SFTPClient.from_transport(self.transport)
        elif configuration.protocol == "ftp":
            self.client = ftplib.FTP()  # noqa: S321  # nosec B321 - plain FTP is kept for legacy FSP servers
            self.client.connect(configuration.host, configuration.port)
            self.client.login(configuration.username, configuration.password)
        else:
            raise ValueError(f"Unsupported FTP protocol: {configuration.protocol}")

    def disconnect(self) -> None:
        self.client.close()
        if self.transport:
            self.transport.close()

    def upload(self, filename: str, content: str | bytes, remote_folder: str | None = None) -> str:
        """Upload content to the server and return the remote path."""
        payload = content.encode("utf-8") if isinstance(content, str) else content
        remote_path = self._remote_path(filename, remote_folder)
        stream = io.BytesIO(payload)
        if self.configuration.protocol == "sftp":
            self.client.putfo(stream, remote_path)
        else:
            self.client.storbinary(f"STOR {remote_path}", stream)
        return remote_path

    def _remote_path(self, filename: str, remote_folder: str | None = None) -> str:
        folder = self.configuration.path if remote_folder is None else remote_folder
        if not folder or folder == ".":
            return filename
        if folder == "/":
            return f"/{filename}"
        return f"{folder.rstrip('/')}/{filename}"
