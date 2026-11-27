###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Integrated PCM v1 negotiation for wav2lip, musetalk, and quicktalk
#    - Added unconnected WebRTC session reaper (20s, scheduled only after the
#      answer is delivered) and offer prep timeout (75s)
#    - Aligned client negotiation budget with the prep timeout (85s)
#    - Hardened close_session / shutdown teardown
#
#  Licensed under the Apache License, Version 2.0 (the "License");
#  you may not use this file except in compliance with the License.
#  You may obtain a copy of the License at
#
#       http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS,
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#  See the License for the specific language governing permissions and
#  limitations under the License.
###############################################################################

import asyncio
from typing import Dict

from aiohttp import web

from server.pcm_stream import PCM_VERSION, supports_pcm
from server.session_manager import MaxSessionError, session_manager
from utils.logger import logger

UNCONNECTED_REAP_SECONDS = 20.0  # starts after the answer is delivered, not during cold prep
OFFER_PREP_TIMEOUT_SECONDS = 75.0
OFFER_CLIENT_TIMEOUT_SECONDS = OFFER_PREP_TIMEOUT_SECONDS + 10.0  # mirrors runtime/providers/lipsync/livetalking.py


def pcm_stream_supported(avatar_id, model_type) -> bool:
    """Delegate PCM v1 eligibility check to server.pcm_stream.supports_pcm."""
    return supports_pcm(PCM_VERSION, avatar_id, model_type)


class RTCManager:
    """WebRTC peer connection manager."""

    def __init__(self, opt):
        self.opt = opt
        self.pcs: set = set()
        self.session_pcs: Dict[str, object] = {}

    async def close_session(self, sessionid: str) -> bool:
        pc = self.session_pcs.pop(sessionid, None)
        if pc is None:
            return False

        avatar_session = session_manager.get_session(sessionid)
        stream = getattr(avatar_session, "_pcm_stream", None)
        if stream is not None:
            stream.stop()
        try:
            await pc.close()
            if avatar_session is not None and getattr(avatar_session, "recording", False):
                await asyncio.to_thread(avatar_session.stop_recording)
        finally:
            self.pcs.discard(pc)
            session_manager.remove_session(sessionid)
        return True

    async def _create_pc_and_answer(self, avatar_session, sessionid, offer):
        from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection
        from aiortc.rtcrtpsender import RTCRtpSender
        from server.webrtc import HumanPlayer

        ice_servers = [RTCIceServer(urls=self.opt.stun)] if getattr(self.opt, "stun", "") else []
        pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=ice_servers))
        self.pcs.add(pc)
        self.session_pcs[sessionid] = pc

        connect_deadline = None

        async def expire_unconnected():
            if self.session_pcs.get(sessionid) is pc and pc.connectionState in ("new", "connecting"):
                logger.warning("Closing unconnected WebRTC session %s", sessionid)
                await self.close_session(sessionid)

        @pc.on("connectionstatechange")
        async def on_connectionstatechange():
            logger.info("Connection state is %s", pc.connectionState)
            if connect_deadline is not None and pc.connectionState in ("connected", "failed", "closed"):
                connect_deadline.cancel()
            if pc.connectionState in ("failed", "closed"):
                if self.session_pcs.get(sessionid) is pc:
                    await self.close_session(sessionid)

        player = HumanPlayer(avatar_session)
        pc.addTrack(player.audio)
        pc.addTrack(player.video)

        capabilities = RTCRtpSender.getCapabilities("video")
        preferences = [c for c in capabilities.codecs if c.name == "H264"]
        preferences += [c for c in capabilities.codecs if c.name == "VP8"]
        preferences += [c for c in capabilities.codecs if c.name == "rtx"]
        transceiver = pc.getTransceivers()[1]
        transceiver.setCodecPreferences(preferences)

        await pc.setRemoteDescription(offer)
        answer = await pc.createAnswer()
        await pc.setLocalDescription(answer)

        if pc.connectionState in ("new", "connecting"):
            def schedule_expiration():
                asyncio.create_task(expire_unconnected())

            connect_deadline = asyncio.get_running_loop().call_later(
                UNCONNECTED_REAP_SECONDS, schedule_expiration
            )

        return pc

    async def _accept_offer(self, params, offer, client_sid=None):
        sessionid = None
        try:
            async with asyncio.timeout(OFFER_PREP_TIMEOUT_SECONDS):
                sessionid = await session_manager.create_session(params, sessionid=client_sid)
                avatar_session = session_manager.get_session(sessionid)
                pc = await self._create_pc_and_answer(avatar_session, sessionid, offer)
        except (Exception, asyncio.CancelledError):
            if sessionid is not None:
                await self.close_session(sessionid)
                session_manager.remove_session(sessionid)
            raise
        return sessionid, avatar_session, pc

    async def handle_offer(self, request):
        from aiortc import RTCSessionDescription

        try:
            params = await request.json()
            if not isinstance(params, dict) or params.get("type") != "offer":
                raise ValueError("Invalid WebRTC offer")
            sdp = params.get("sdp")
            if not isinstance(sdp, str) or not sdp.strip():
                raise ValueError("SDP is required")
            offer = RTCSessionDescription(sdp=sdp, type="offer")
            sessionid, avatar_session, pc = await self._accept_offer(params, offer)
        except TimeoutError:
            logger.warning("Timed out preparing WebRTC offer")
            return web.json_response({"code": -1, "msg": "Worker offer preparation timed out"})
        except (MaxSessionError, ValueError, FileNotFoundError) as exc:
            logger.warning("Rejecting offer: %s", exc)
            return web.json_response({"code": -1, "msg": str(exc)})

        version = params.get("pcm_stream_version")
        pcm_enabled = supports_pcm(version, avatar_session.opt.avatar_id, avatar_session.opt.model)
        avatar_session._pcm_auto_choreography = params.get("auto_choreography", True) is not False
        avatar_session._pcm_stream_allowed = pcm_enabled
        return web.json_response(
            {
                "code": 0,
                **({"pcm_stream_version": PCM_VERSION} if pcm_enabled else {}),
                "sdp": pc.localDescription.sdp,
                "type": pc.localDescription.type,
                "sessionid": sessionid,
                "model": avatar_session.opt.model,
                "avatar_id": avatar_session.opt.avatar_id,
            }
        )

    async def handle_whep(self, request):
        from aiortc import RTCSessionDescription

        params = dict(request.query)
        client_sid = params.pop("sessionid", None)
        offer_sdp = await request.text()
        offer = RTCSessionDescription(sdp=offer_sdp, type="offer")

        try:
            sessionid, _, pc = await self._accept_offer(params, offer, client_sid)
        except TimeoutError:
            logger.warning("Timed out preparing WHEP offer")
            return web.Response(status=504, text="Worker offer preparation timed out")
        except MaxSessionError as exc:
            logger.warning("Rejecting whep: %s", exc)
            return web.Response(status=503, text=str(exc))
        except (ValueError, FileNotFoundError) as exc:
            return web.Response(status=400, text=str(exc))

        return web.Response(
            status=201,
            content_type="application/sdp",
            text=pc.localDescription.sdp,
            headers={"X-Session-ID": sessionid},
        )

    async def handle_rtcpush(self, push_url: str, sessionid: str):
        import aiohttp
        from aiortc import RTCPeerConnection, RTCSessionDescription
        from server.webrtc import HumanPlayer

        await session_manager.create_session({}, sessionid)
        avatar_session = session_manager.get_session(sessionid)

        pc = RTCPeerConnection()
        self.pcs.add(pc)

        @pc.on("connectionstatechange")
        async def on_connectionstatechange():
            logger.info("Connection state is %s", pc.connectionState)
            if pc.connectionState == "failed":
                await pc.close()
                self.pcs.discard(pc)

        player = HumanPlayer(avatar_session)
        pc.addTrack(player.audio)
        pc.addTrack(player.video)

        await pc.setLocalDescription(await pc.createOffer())
        async with aiohttp.ClientSession() as session:
            async with session.post(push_url, data=pc.localDescription.sdp) as response:
                answer_sdp = await response.text()
        await pc.setRemoteDescription(RTCSessionDescription(sdp=answer_sdp, type="answer"))

    async def shutdown(self):
        await asyncio.gather(*(self.close_session(sid) for sid in list(self.session_pcs)))
        coros = [pc.close() for pc in self.pcs]
        await asyncio.gather(*coros)
        self.pcs.clear()
