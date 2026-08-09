import logging
import queue
import threading
import uuid

from app.call_manager import IncomingCall, call_manager, extract_called_number, extract_sip_user

logger = logging.getLogger(__name__)

try:
    import pjsua2 as pj

    PJSUA2_AVAILABLE = True
except ImportError:
    pj = None
    PJSUA2_AVAILABLE = False
    logger.warning("pjsua2 is not installed — SIP service will run in stub mode")


if PJSUA2_AVAILABLE:

    class SipCall(pj.Call):
        def __init__(self, acc, call_id=pj.PJSUA_INVALID_ID):
            super().__init__(acc, call_id)
            self._call_uuid = str(uuid.uuid4())
            self._device_id = ""
            self._outgoing = False
            self._accepted_notified = False
            self._transfer_pending = False

        def set_device_id(self, device_id: str) -> None:
            self._device_id = device_id

        def send_ringing(self) -> None:
            op = pj.CallOpParam()
            op.statusCode = 180
            pj.Call.answer(self, op)

        def accept_call(self) -> None:
            op = pj.CallOpParam(True)
            op.statusCode = 200
            pj.Call.answer(self, op)

        def reject_call(self) -> None:
            op = pj.CallOpParam()
            pj.Call.hangup(self, op)

        def hangup_call(self) -> None:
            op = pj.CallOpParam()
            pj.Call.hangup(self, op)

        def send_dtmf(self, digit: str) -> None:
            param = pj.CallSendDtmfParam()
            param.digits = digit
            pj.Call.sendDtmf(self, param)

        def set_call_hold(self, held: bool) -> None:
            op = pj.CallOpParam(True)
            if held:
                pj.Call.setHold(self, op)
            else:
                op.opt.flag = pj.PJSUA_CALL_UNHOLD
                op.opt.audioCount = 1
                op.opt.videoCount = 0
                pj.Call.reinvite(self, op)

        def blind_transfer(self, target: str, domain: str, port: int) -> None:
            self._transfer_pending = True
            dest_uri = _build_dest_uri(target, domain, port)
            op = pj.CallOpParam()
            pj.Call.xfer(self, dest_uri, op)

        def _disconnect_reason(self) -> str:
            if getattr(self, "_transfer_pending", False):
                return "transferred"
            try:
                ci = self.getInfo()
                code = ci.lastStatusCode
                if code == 486:
                    return "busy"
                if code == 487:
                    return "cancelled"
                if code == 603:
                    return "declined"
                if code >= 400:
                    return "failed"
            except Exception:
                pass
            return "remote_hangup"

        def onCallMediaState(self, prm) -> None:
            from app.audio_bridge import attach_bridge, get_bridge
            from app.device_manager import device_manager

            if not self._device_id:
                return
            ci = self.getInfo()
            for i, mi in enumerate(ci.media):
                if (
                    mi.type == pj.PJMEDIA_TYPE_AUDIO
                    and mi.status == pj.PJSUA_CALL_MEDIA_ACTIVE
                ):
                    if attach_bridge(
                        self,
                        self._call_uuid,
                        self._device_id,
                        existing=get_bridge(self._call_uuid),
                    ):
                        if not self._accepted_notified:
                            self._accepted_notified = True
                            device_manager.notify_call_accepted(
                                self._device_id, self._call_uuid
                            )
                    return

        def onCallState(self, prm) -> None:
            from app.audio_bridge import detach_bridge
            from app.device_manager import device_manager

            ci = self.getInfo()
            if self._outgoing and self._device_id:
                if ci.state == pj.PJSIP_INV_STATE_EARLY:
                    device_manager.notify_call_ringing(self._device_id, self._call_uuid)

            if ci.state == pj.PJSIP_INV_STATE_DISCONNECTED:
                from app.pending_call import pending_call_manager

                pending_call_manager.cancel(self._call_uuid, self._disconnect_reason())
                detach_bridge(self._call_uuid)
                call_manager.remove_call(self._call_uuid)
                if self._device_id:
                    reason = (
                        self._disconnect_reason()
                        if self._outgoing
                        else "remote_hangup"
                    )
                    device_manager.notify_call_ended(
                        self._device_id, self._call_uuid, reason=reason
                    )

    class SipAccount(pj.Account):
        def onIncomingCall(self, prm):
            call = SipCall(self, prm.callId)
            ci = call.getInfo()
            caller = extract_sip_user(ci.remoteUri)
            called = extract_called_number(ci.localUri, ci.remoteUri)
            logger.info("Incoming SIP call: %s -> %s", caller, called)

            incoming = IncomingCall(
                call_id=call._call_uuid,
                caller=caller,
                called=called,
                sip_call=call,
            )
            call_manager.register_call(incoming)
            call_manager.emit_incoming(incoming)


    def _build_dest_uri(dest: str, domain: str, port: int) -> str:
        if port == 5060:
            return f"sip:{dest}@{domain}"
        return f"sip:{dest}@{domain}:{port}"

    def _apply_outgoing_caller_id(prm, caller_ext: str, domain: str) -> None:
        local_uri = f"sip:{caller_ext}@{domain}"
        prm.txOption.localUri = local_uri
        for header_name, header_value in (
            ("P-Asserted-Identity", f"<{local_uri}>"),
            ("Remote-Party-ID", f'"{caller_ext}" <{local_uri}>;party=calling;privacy=off;screen=no'),
        ):
            hdr = pj.SipHeader()
            hdr.hName = header_name
            hdr.hValue = header_value
            prm.txOption.headers.append(hdr)


class SipService:
    def __init__(
        self,
        domain: str,
        username: str,
        password: str,
        registrar: str,
        port: int,
        auth_mode: str = "ip",
        register: bool = False,
    ):
        self._cfg = {
            "domain": domain,
            "username": username or "sip2go",
            "password": password,
            "registrar": registrar,
            "port": port,
            "auth_mode": auth_mode,
            "register": register,
        }
        self._thread: threading.Thread | None = None
        self._ep = None
        self._acc = None
        self._running = False
        self._cmd_queue: queue.Queue = queue.Queue()

    @property
    def available(self) -> bool:
        return PJSUA2_AVAILABLE

    def start(self) -> None:
        if self._running:
            return
        if not PJSUA2_AVAILABLE:
            logger.error("Cannot start SIP service: pjsua2 is not installed")
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, name="sip-service", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self._cmd_queue.put(None)
        if self._thread:
            self._thread.join(timeout=5)
        self._thread = None
        self._ep = None
        self._acc = None

    def reload(self, **kwargs) -> None:
        self.stop()
        self._cfg.update(kwargs)
        self.start()

    def run_sync(self, fn) -> None:
        if threading.current_thread() is self._thread:
            fn()
            return
        done = threading.Event()
        error: list[BaseException] = []

        def wrapper() -> None:
            try:
                fn()
            except BaseException as exc:
                error.append(exc)
            finally:
                done.set()

        self._cmd_queue.put(wrapper)
        if not done.wait(timeout=10):
            raise TimeoutError("SIP operation timed out")
        if error:
            raise error[0]

    def make_outgoing_call(
        self, call_id: str, device_id: str, caller_ext: str, dest: str
    ) -> None:
        if not PJSUA2_AVAILABLE or not self._acc:
            raise RuntimeError("SIP service is not ready")

        call = SipCall(self._acc)
        call._call_uuid = call_id
        call._device_id = device_id
        call._outgoing = True

        dest_uri = _build_dest_uri(dest, self._cfg["domain"], self._cfg["port"])
        prm = pj.CallOpParam(True)
        _apply_outgoing_caller_id(prm, caller_ext, self._cfg["domain"])
        call.makeCall(dest_uri, prm)

        session = IncomingCall(
            call_id=call_id,
            caller=caller_ext,
            called=dest,
            device_id=device_id,
            outgoing=True,
            sip_call=call,
        )
        call_manager.register_call(session)
        logger.info("Outgoing SIP call: %s -> %s via %s", caller_ext, dest, dest_uri)

    def _run(self) -> None:
        ep = pj.Endpoint()
        ep.libCreate()

        ep_cfg = pj.EpConfig()
        ep_cfg.medConfig.clockRate = 8000
        ep_cfg.medConfig.sndClockRate = 8000
        ep_cfg.medConfig.channelCount = 1
        ep.libInit(ep_cfg)
        ep.libRegisterThread("sip-main")

        try:
            ep.audDevManager().setNullDev()
        except Exception:
            logger.warning("Could not set null audio device")

        tcfg = pj.TransportConfig()
        tcfg.port = self._cfg["port"]
        ep.transportCreate(pj.PJSIP_TRANSPORT_UDP, tcfg)
        ep.libStart()

        user = self._cfg["username"]
        domain = self._cfg["domain"]
        use_password = self._cfg["auth_mode"] == "password" and bool(self._cfg["password"])

        acc_cfg = pj.AccountConfig()
        acc_cfg.idUri = f"sip:{user}@{domain}"
        acc_cfg.regConfig.registerOnAdd = bool(self._cfg["register"])
        # Avoid post-answer UPDATE that recreates the RTP port and breaks our bridge.
        acc_cfg.mediaConfig.lockCodecEnabled = False

        if self._cfg["register"] and self._cfg["registrar"]:
            acc_cfg.regConfig.registrarUri = self._cfg["registrar"]

        if use_password:
            cred = pj.AuthCredInfo("digest", "*", user, 0, self._cfg["password"])
            acc_cfg.sipConfig.authCreds.append(cred)

        acc = SipAccount()
        acc.create(acc_cfg)

        self._ep = ep
        self._acc = acc

        if self._cfg["auth_mode"] == "ip":
            logger.info(
                "SIP listener on UDP %s (auth by IP, no registration)",
                self._cfg["port"],
            )
        elif self._cfg["register"]:
            logger.info("SIP registered as sip:%s@%s", user, domain)
        else:
            logger.info("SIP account sip:%s@%s (listen only)", user, domain)

        try:
            while self._running:
                ep.libHandleEvents(20)
                self._drain_commands()
        finally:
            try:
                ep.libDestroy()
            except Exception:
                logger.exception("Error destroying PJSIP endpoint")
            logger.info("SIP service stopped")

    def _drain_commands(self) -> None:
        while True:
            try:
                cmd = self._cmd_queue.get_nowait()
            except queue.Empty:
                break
            if cmd is None:
                self._running = False
                break
            try:
                cmd()
            except Exception:
                logger.exception("SIP command failed")


sip_service: SipService | None = None
