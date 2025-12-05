"""Flask service to convert Just My Socks subscriptions into Clash configs."""
from __future__ import annotations

import base64
import binascii
import json
import logging
from dataclasses import dataclass
from typing import Dict, List
from urllib.parse import quote, unquote

import requests
from flask import Flask, Response, jsonify, request

app = Flask(__name__)
logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)


class ClashNode:
    def to_clash(self) -> Dict[str, object]:
        raise NotImplementedError


@dataclass
class ShadowsocksNode(ClashNode):
    """Represents a single Shadowsocks node."""

    name: str
    server: str
    port: int
    method: str
    password: str
    plugin: str | None = None
    plugin_opts: str | None = None

    def to_clash(self) -> Dict[str, object]:
        entry: Dict[str, object] = {
            "name": self.name,
            "type": "ss",
            "server": self.server,
            "port": self.port,
            "cipher": self.method,
            "password": self.password,
            "udp": True,
        }
        if self.plugin:
            entry["plugin"] = self.plugin
        if self.plugin_opts:
            entry["plugin-opts"] = self._parse_plugin_opts()
        return entry

    def _parse_plugin_opts(self) -> Dict[str, str]:
        opts: Dict[str, str] = {}
        if not self.plugin_opts:
            return opts
        for part in self.plugin_opts.split(";"):
            if not part:
                continue
            if "=" in part:
                key, value = part.split("=", 1)
                opts[key] = value
            else:
                opts[part] = "true"
        return opts


@dataclass
class VmessNode(ClashNode):
    name: str
    server: str
    port: int
    uuid: str
    alter_id: int = 0
    cipher: str = "auto"
    network: str = "tcp"
    tls: bool = False
    servername: str | None = None
    udp: bool = True
    ws_path: str | None = None
    ws_headers: Dict[str, str] | None = None
    grpc_service: str | None = None
    alpn: List[str] | None = None

    def to_clash(self) -> Dict[str, object]:
        entry: Dict[str, object] = {
            "name": self.name,
            "type": "vmess",
            "server": self.server,
            "port": self.port,
            "uuid": self.uuid,
            "alterId": self.alter_id,
            "cipher": self.cipher or "auto",
            "udp": self.udp,
        }
        if self.network and self.network != "tcp":
            entry["network"] = self.network
        if self.tls:
            entry["tls"] = True
        if self.servername:
            entry["servername"] = self.servername
        if self.alpn:
            entry["alpn"] = self.alpn
        if self.network == "ws":
            ws_opts: Dict[str, object] = {}
            if self.ws_path:
                ws_opts["path"] = self.ws_path
            if self.ws_headers:
                ws_opts["headers"] = self.ws_headers
            if ws_opts:
                entry["ws-opts"] = ws_opts
        if self.network == "grpc" and self.grpc_service:
            entry["grpc-opts"] = {"grpc-service-name": self.grpc_service}
        return entry


class SubscriptionError(Exception):
    pass


def normalize_base64(data: str) -> str:
    padding = (-len(data)) % 4
    return data + "=" * padding


def fetch_subscription(url: str) -> str:
    try:
        response = requests.get(url, timeout=15)
        response.raise_for_status()
        return response.text.strip()
    except requests.RequestException as exc:
        raise SubscriptionError(f"Failed to fetch subscription: {exc}") from exc


def decode_subscription_payload(payload: str) -> List[str]:
    text = payload.strip()
    if not text:
        raise SubscriptionError("Subscription payload is empty")

    condensed = "".join(text.split())
    if condensed:
        try:
            decoded = base64.b64decode(normalize_base64(condensed)).decode("utf-8")
            decoded_nodes = [line.strip() for line in decoded.splitlines() if line.strip()]
            if decoded_nodes and all(_is_supported_scheme(node) for node in decoded_nodes):
                return decoded_nodes
        except (binascii.Error, UnicodeDecodeError):
            pass

    parts = [line.strip() for line in text.splitlines() if line.strip()]
    if not parts:
        raise SubscriptionError("No nodes found in subscription")
    return parts


def parse_shadowsocks_uri(uri: str) -> ShadowsocksNode:
    if not uri.startswith("ss://"):
        raise SubscriptionError("Unsupported node type: only ss:// links are supported")

    fragment = ""
    if "#" in uri:
        uri, fragment = uri.split("#", 1)
    fragment = unquote(fragment) if fragment else "JustMySocks"

    plugin = None
    plugin_opts = None
    if "?" in uri:
        uri, query = uri.split("?", 1)
        for item in query.split("&"):
            if not item:
                continue
            key, value = (item.split("=", 1) + [""])[:2]
            if key == "plugin":
                if value:
                    plugin_info = unquote(value)
                    if ";" in plugin_info:
                        plugin, plugin_opts = plugin_info.split(";", 1)
                    else:
                        plugin = plugin_info
                else:
                    plugin = ""

    raw = uri[5:]
    if "@" not in raw:
        try:
            decoded = base64.b64decode(normalize_base64(raw)).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError) as exc:
            raise SubscriptionError(f"Invalid Shadowsocks URI encoding: {exc}") from exc
    else:
        decoded = raw

    if "@" not in decoded:
        raise SubscriptionError("Invalid Shadowsocks URI format")

    userinfo, serverinfo = decoded.split("@", 1)
    if ":" not in userinfo:
        raise SubscriptionError("Invalid userinfo in Shadowsocks URI")
    method, password = userinfo.split(":", 1)

    if ":" not in serverinfo:
        raise SubscriptionError("Invalid server info in Shadowsocks URI")
    host, port_str = serverinfo.rsplit(":", 1)
    try:
        port = int(port_str)
    except ValueError as exc:
        raise SubscriptionError("Port must be an integer") from exc

    return ShadowsocksNode(
        name=fragment or f"{host}:{port}",
        server=host,
        port=port,
        method=method,
        password=password,
        plugin=plugin,
        plugin_opts=plugin_opts,
    )


def parse_vmess_uri(uri: str) -> VmessNode:
    if not uri.startswith("vmess://"):
        raise SubscriptionError("Unsupported node type: only vmess:// links are supported here")

    raw = uri[8:]
    try:
        decoded = base64.b64decode(normalize_base64(raw)).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError) as exc:
        raise SubscriptionError(f"Invalid VMess URI encoding: {exc}") from exc

    try:
        data = json.loads(decoded)
    except json.JSONDecodeError as exc:
        raise SubscriptionError(f"Invalid VMess JSON payload: {exc}") from exc

    server = data.get("add")
    port = data.get("port")
    uuid = data.get("id")
    if not (server and port and uuid):
        raise SubscriptionError("VMess link missing server, port, or uuid")

    try:
        port_int = int(port)
    except (TypeError, ValueError) as exc:
        raise SubscriptionError("VMess port must be an integer") from exc

    name = data.get("ps") or data.get("name") or f"{server}:{port}"
    cipher = data.get("scy") or data.get("cipher") or "auto"
    alter_raw = data.get("aid") if data.get("aid") is not None else data.get("alterId", 0)
    try:
        alter_id = int(alter_raw or 0)
    except (TypeError, ValueError):
        alter_id = 0

    network = (data.get("net") or "tcp").lower()
    tls_flag = str(data.get("tls") or "").lower()
    tls_enabled = tls_flag in {"tls", "true", "1", "on"}
    servername = data.get("sni") or (data.get("host") if tls_enabled else None)
    udp_enabled = bool(data.get("udp", True))
    ws_path = data.get("path") if network == "ws" else None
    host_header = data.get("host") if network == "ws" else None
    ws_headers = {"Host": host_header} if host_header else None
    grpc_service = data.get("servicename") or data.get("serviceName")
    alpn_field = data.get("alpn")
    if isinstance(alpn_field, str):
        alpn = [token.strip() for token in alpn_field.split(",") if token.strip()]
    elif isinstance(alpn_field, list):
        alpn = [str(token) for token in alpn_field if str(token).strip()]
    else:
        alpn = None

    return VmessNode(
        name=name,
        server=server,
        port=port_int,
        uuid=str(uuid),
        alter_id=alter_id,
        cipher=cipher,
        network=network,
        tls=tls_enabled,
        servername=servername,
        udp=udp_enabled,
        ws_path=ws_path,
        ws_headers=ws_headers,
        grpc_service=grpc_service,
        alpn=alpn,
    )


def parse_subscription_entry(entry: str) -> ClashNode:
    if entry.startswith("ss://"):
        return parse_shadowsocks_uri(entry)
    if entry.startswith("vmess://"):
        return parse_vmess_uri(entry)
    raise SubscriptionError("Unsupported node scheme. Only ss:// and vmess:// are supported.")


def _is_supported_scheme(entry: str) -> bool:
    return entry.startswith("ss://") or entry.startswith("vmess://")


def build_clash_config(nodes: List[ClashNode]) -> Dict[str, object]:
    proxies = [node.to_clash() for node in nodes]
    proxy_names = [node.name for node in nodes]
    return {
        "port": 7890,
        "socks-port": 7891,
        "mode": "Rule",
        "allow-lan": False,
        "log-level": "info",
        "proxies": proxies,
        "proxy-groups": [
            {
                "name": "JustMySocks",
                "type": "select",
                "proxies": proxy_names,
            },
            {
                "name": "Auto",
                "type": "url-test",
                "url": "https://www.gstatic.com/generate_204",
                "interval": 300,
                "tolerance": 50,
                "proxies": proxy_names,
            },
        ],
        "rules": [
            "MATCH,JustMySocks",
        ],
    }


def to_yaml(value, indent: int = 0) -> str:
    space = " " * indent
    if isinstance(value, dict):
        lines: List[str] = []
        for key, val in value.items():
            if isinstance(val, (dict, list)):
                lines.append(f"{space}{key}:")
                lines.append(to_yaml(val, indent + 2))
            else:
                lines.append(f"{space}{key}: {format_scalar(val)}")
        return "\n".join(lines)
    if isinstance(value, list):
        lines = []
        for item in value:
            if isinstance(item, (dict, list)):
                lines.append(f"{space}-")
                lines.append(to_yaml(item, indent + 2))
            else:
                lines.append(f"{space}- {format_scalar(item)}")
        return "\n".join(lines)
    return f"{space}{format_scalar(value)}"


def format_scalar(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if not text:
        return "''"
    if any(c in text for c in [":", "#", "\n", ",", " "]):
        escaped = text.replace("'", "''")
        return f"'{escaped}'"
    return text


def _extract_subscription_url() -> str | None:
    query_raw = request.query_string.decode("utf-8", errors="ignore")
    manual = _extract_from_raw_query(query_raw)
    if manual:
        return manual

    arg_value = request.args.get("url")
    return _sanitize_url(arg_value)


def _extract_from_raw_query(query_raw: str) -> str | None:
    marker = "url="
    if not query_raw or marker not in query_raw:
        return None
    has_extra_keys = any(key != "url" for key in request.args.keys())
    if not has_extra_keys and request.args:
        return None
    _, _, remainder = query_raw.partition(marker)
    if not remainder:
        return None
    decoded = unquote(remainder)
    return _sanitize_url(decoded)


def _sanitize_url(value: str | None) -> str | None:
    if not value:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    # 允许用户把原始 URL 中的 `&` 写成 `|`，避免浏览器拆分多个参数
    normalized = stripped.replace("|", "&")
    return normalized or None


@app.route("/convert", methods=["GET"])
def convert_endpoint():
    subscription_url = _extract_subscription_url()
    if not subscription_url:
        return (
            jsonify({"error": "Missing subscription URL. Provide via `url` query parameter."}),
            400,
        )
    logger.info("Processing subscription: %s", subscription_url)
    try:
        payload = fetch_subscription(subscription_url)
        entries = decode_subscription_payload(payload)
        nodes = [parse_subscription_entry(entry) for entry in entries]
        config = build_clash_config(nodes)
    except SubscriptionError as exc:
        return jsonify({"error": str(exc)}), 400

    yaml_output = to_yaml(config)
    return Response(yaml_output, mimetype="text/yaml")


@app.route("/")
def index():
    example_url = request.url_root.rstrip("/") + "/convert?url=" + quote("https://example.com/sub.txt", safe="")
    return jsonify(
        {
            "message": "Use /convert?url=<JustMySocks subscription link> to obtain Clash YAML.",
            "example": example_url,
        }
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001, debug=True)
