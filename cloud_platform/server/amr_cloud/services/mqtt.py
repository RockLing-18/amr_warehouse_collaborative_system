from __future__ import annotations

import asyncio
import json
import logging
import ssl

import aiomqtt
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties

from .. import topics
from ..config import Settings
from ..errors import CloudError
from .events import Runtime

log = logging.getLogger("amr_cloud")


class MqttLink:
    def __init__(self, runtime: Runtime):
        self.runtime, self.settings = runtime, runtime.settings
        self.connected = False
        self._task: asyncio.Task | None = None
        self._stopping = asyncio.Event()
        self._outbox: list[tuple[str, dict, object, float]] = []

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="cloud-mqtt")

    @staticmethod
    def _connect_properties() -> Properties:
        properties = Properties(PacketTypes.CONNECT)
        properties.SessionExpiryInterval = 3600
        return properties

    async def stop(self) -> None:
        self._stopping.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run(self) -> None:
        delay = 1
        while not self._stopping.is_set():
            try:
                tls = ssl.create_default_context(cafile=self.settings.mqtt_ca_file) if self.settings.mqtt_tls else None
                if self.settings.mqtt_tls:
                    tls.check_hostname = True
                    tls.minimum_version = ssl.TLSVersion.TLSv1_2
                async with aiomqtt.Client(
                    hostname=self.settings.mqtt_host, port=self.settings.mqtt_port,
                    username=self.settings.mqtt_username or None, password=self.settings.mqtt_password or None,
                    identifier="amr_cloud", protocol=aiomqtt.ProtocolVersion.V5,
                    tls_context=tls, keepalive=30, clean_start=False,
                    max_queued_incoming_messages=1000, max_inflight_messages=20,
                    properties=self._connect_properties(),
                ) as client:
                    self._client = client
                    self.connected = True
                    delay = 1
                    log.info("MQTT connected: %s:%s tls=%s", self.settings.mqtt_host, self.settings.mqtt_port, self.settings.mqtt_tls)
                    if not self.settings.mqtt_tls:
                        log.warning("MQTT 使用明文连接：仅限本地开发，禁止公网部署")
                    for topic in topics.SUBSCRIBE.values():
                        await client.subscribe(topic, qos=1)
                    import time
                    pending, self._outbox = self._outbox, []
                    for topic, payload, properties, enqueued in pending:
                        if time.monotonic() - enqueued <= 600:
                            await client.publish(topic, json.dumps(payload, ensure_ascii=False), qos=1, retain=False, properties=properties)
                    async for message in client.messages:
                        try:
                            payload = json.loads(message.payload.decode("utf-8"))
                            if not isinstance(payload, dict):
                                raise ValueError("payload must be object")
                            wid = topics.warehouse_from_topic(str(message.topic))
                            if not wid or payload.get("warehouse_id", wid) != wid:
                                log.warning("reject cross-warehouse/topic mismatch: %s", message.topic)
                                continue
                            await self._dispatch(str(message.topic), wid, payload)
                        except (ValueError, UnicodeDecodeError, KeyError, TypeError) as exc:
                            log.warning("discard malformed MQTT message on %s: %s", message.topic, exc)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("MQTT disconnected: %s; reconnect in %ss", exc, delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)
            finally:
                self.connected = False

    async def _dispatch(self, topic: str, wid: str, payload: dict) -> None:
        for key, template in topics.SUBSCRIBE.items():
            if topic == template.replace("+", wid):
                if key == "register": await self.runtime.handle_register(wid, payload)
                elif key == "heartbeat": await self.runtime.handle_heartbeat(wid, payload)
                elif key == "robot": await self.runtime.handle_robots(wid, payload)
                elif key == "task_status": await self.runtime.handle_task_status(wid, payload)
                return

    async def publish(self, topic: str, payload: dict, *, properties=None) -> None:
        if not self.connected:
            # In-memory outbox survives a broker outage, but not a Cloud restart.
            # MQTT 5 message expiry bounds delivery after a long outage.
            import time
            if len(self._outbox) >= 1000:
                raise CloudError(503, "INTERNAL", "MQTT 待发队列已满，请稍后重试")
            self._outbox.append((topic, payload, properties, time.monotonic()))
            log.warning("MQTT disconnected; command queued for at most 600s: %s", topic)
            return
        # asyncio.timeout 是 3.11+ 才有的；用 wait_for 保持 3.10 兼容（语义等价）。
        await asyncio.wait_for(
            self.runtime.mqtt._client.publish(topic, json.dumps(payload, ensure_ascii=False), qos=1, retain=False, properties=properties),
            timeout=10,
        )

    @property
    def _client(self):
        # Assigned by _run; kept private to prevent accidental clean_start/session changes.
        return self.__client

    @_client.setter
    def _client(self, value):
        self.__client = value
