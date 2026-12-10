import logging
import secrets

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.call_manager import call_manager
from app.config import settings
from app.gateway_settings import get as gateway_get
from app.database import SessionLocal
from app.device_manager import device_manager
from app.models import EndpointMapping, get_organization_name
from app.protocol import MsgType, ctrl, unpack_audio
from app.audio_bridge import push_device_audio
from app.reconnect_grace import reconnect_grace
from app.socket_tuning import tune_websocket

logger = logging.getLogger(__name__)
router = APIRouter()


async def _verify_device(device_id: str, token: str) -> bool:
    async with SessionLocal() as session:
        result = await session.execute(
            select(EndpointMapping).where(
                EndpointMapping.device_id == device_id,
                EndpointMapping.enabled.is_(True),
            )
        )
        mapping = result.scalar_one_or_none()
    if not mapping:
        return False
    return secrets.compare_digest(mapping.device_token, token)


@router.websocket(settings.ws_device_path)
async def device_ws(websocket: WebSocket) -> None:
    await websocket.accept()
    tune_websocket(websocket)
    session = None
    device_id = ""

    try:
        raw = await websocket.receive_json()
        if raw.get("type") != MsgType.REGISTER:
            await websocket.send_json(
                ctrl(MsgType.ERROR, message="expected register message")
            )
            await websocket.close(code=4400)
            return

        device_id = str(raw.get("device_id", "")).strip()
        token = str(raw.get("token", "")).strip()
        if not device_id or not token:
            await websocket.send_json(ctrl(MsgType.ERROR, message="device_id and token required"))
            await websocket.close(code=4401)
            return

        if not await _verify_device(device_id, token):
            await websocket.send_json(ctrl(MsgType.ERROR, message="invalid credentials"))
            await websocket.close(code=4403)
            return

        fcm_token = str(raw.get("fcm_token", "")).strip()
        if fcm_token:
            async with SessionLocal() as session:
                result = await session.execute(
                    select(EndpointMapping).where(EndpointMapping.device_id == device_id)
                )
                mapping = result.scalar_one_or_none()
                if mapping:
                    mapping.fcm_token = fcm_token
                    await session.commit()

        session = device_manager.register(device_id, websocket)
        async with SessionLocal() as db_session:
            organization_name = await get_organization_name(db_session)
        await websocket.send_json(
            ctrl(
                MsgType.REGISTERED,
                device_id=device_id,
                ok=True,
                reconnect_grace_sec=gateway_get().call_reconnect_seconds,
                organization_name=organization_name,
            )
        )
        await reconnect_grace.on_device_online(device_id)
        await reconnect_grace.deliver_pending_ended(device_id)
        await device_manager.resync_active_call(device_id)

        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break

            if "text" in message:
                await _handle_control(device_id, message["text"])
            elif "bytes" in message:
                await _handle_audio(device_id, message["bytes"])

    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("WebSocket error for device %s", device_id)
    finally:
        if device_id:
            await reconnect_grace.on_device_offline(device_id)
            device_manager.unregister(device_id)


async def _handle_control(device_id: str, raw_text: str) -> None:
    import json

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError:
        return

    msg_type = data.get("type")
    call_id = data.get("call_id", "")

    if msg_type == MsgType.ACCEPT:
        ok = await call_manager.accept(call_id, device_id)
        if not ok:
            dev = device_manager.get(device_id)
            if dev:
                await dev.send_control(ctrl(MsgType.ERROR, message="call not found", call_id=call_id))

    elif msg_type == MsgType.REJECT:
        ok = await call_manager.reject(call_id, device_id)
        if ok:
            device_manager.notify_call_ended(device_id, call_id, reason="rejected")

    elif msg_type == MsgType.HANGUP:
        ok = await call_manager.hangup(call_id, device_id)
        if ok:
            device_manager.notify_call_ended(device_id, call_id, reason="hangup")

    elif msg_type == MsgType.DIAL:
        number = str(data.get("number", "")).strip()
        ok, new_call_id, err = await call_manager.dial(device_id, number)
        dev = device_manager.get(device_id)
        if not dev:
            return
        if ok:
            call = call_manager.get_call(new_call_id)
            dest = call.called if call else number
            caller = call.caller if call else ""
            device_manager.notify_dialing(device_id, new_call_id, dest, caller)
        else:
            await dev.send_control(ctrl(MsgType.ERROR, message=err or "dial failed"))

    elif msg_type == MsgType.PING:
        dev = device_manager.get(device_id)
        if dev:
            await dev.send_control(ctrl(MsgType.PONG))

    elif msg_type == MsgType.DTMF:
        digit = str(data.get("digit", "")).strip()
        ok = await call_manager.send_dtmf(call_id, device_id, digit)
        if not ok:
            dev = device_manager.get(device_id)
            if dev:
                await dev.send_control(
                    ctrl(MsgType.ERROR, message="dtmf failed", call_id=call_id)
                )

    elif msg_type == MsgType.HOLD:
        held = bool(data.get("held", True))
        ok = await call_manager.set_hold(call_id, device_id, held)
        if not ok:
            dev = device_manager.get(device_id)
            if dev:
                await dev.send_control(
                    ctrl(MsgType.ERROR, message="hold failed", call_id=call_id)
                )

    elif msg_type == MsgType.TRANSFER:
        target = str(data.get("target", "")).strip()
        ok, err = await call_manager.blind_transfer(call_id, device_id, target)
        if not ok:
            dev = device_manager.get(device_id)
            if dev:
                await dev.send_control(
                    ctrl(
                        MsgType.ERROR,
                        message=err or "transfer failed",
                        call_id=call_id,
                    )
                )


async def _handle_audio(device_id: str, payload: bytes) -> None:
    try:
        call_id, opus = unpack_audio(payload)
    except ValueError:
        return
    from app.audio_bridge import get_bridge

    if get_bridge(call_id) is None:
        return
    dev = device_manager.get(device_id)
    if not dev:
        return
    if dev.active_call_id and dev.active_call_id != call_id:
        return
    push_device_audio(call_id, opus)
