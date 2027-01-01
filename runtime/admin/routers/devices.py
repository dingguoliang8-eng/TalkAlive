"""Admin device management routes and device Bearer-token endpoints."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import (
    APIRouter,
    Request,
    Response,
)
from fastapi.responses import JSONResponse

from runtime.admin.routers.deps import (
    DeviceCreateRequest,
    DeviceHeartbeatRequest,
    DevicePatchRequest,
    DeviceRoleAssignRequest,
    _authenticate_device,
    _client_ip,
    _sanitize_role_for_client,
    check_admin_access,
)
from runtime.admin.security import api_error
from runtime.db.store import AssetDisabledError

logger = logging.getLogger(__name__)


def register_devices_routes(admin_router: APIRouter, state: Any) -> None:
    @admin_router.get("/devices")
    def admin_list_devices(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        devs = state.store.list_devices(
            offline_after_seconds=state.config.admin.device_offline_seconds
        )
        return JSONResponse({"devices": devs})

    @admin_router.post("/devices")
    def admin_create_device(request: Request, body: DeviceCreateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            dev, raw_token = state.store.create_device(
                body.device_name,
                body.device_type,
                role_id=body.role_id,
                notes=body.notes,
            )
            return JSONResponse(status_code=201, content={"device": dev, "device_token": raw_token})
        except AssetDisabledError as exc:
            return api_error(422, exc.code, str(exc))
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.patch("/devices/{device_id}")
    def admin_patch_device(request: Request, device_id: str, body: DevicePatchRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            dev = state.store.update_device(
                device_id,
                device_name=body.device_name,
                device_type=body.device_type,
                notes=body.notes,
            )
            return JSONResponse({"device": dev})
        except KeyError:
            return api_error(404, "NOT_FOUND", "设备不存在")
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.delete("/devices/{device_id}")
    def admin_delete_device(request: Request, device_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            state.store.delete_device(device_id)
            return JSONResponse({"ok": True})
        except KeyError:
            return api_error(404, "NOT_FOUND", "设备不存在")

    @admin_router.post("/devices/{device_id}/rotate-token")
    def admin_rotate_device_token(request: Request, device_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            dev, raw_token = state.store.rotate_device_token(device_id)
            return JSONResponse({"device": dev, "device_token": raw_token})
        except KeyError:
            return api_error(404, "NOT_FOUND", "设备不存在")

    @admin_router.post("/devices/{device_id}/revoke")
    def admin_revoke_device(request: Request, device_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            dev = state.store.revoke_device(device_id)
            return JSONResponse({"device": dev})
        except KeyError:
            return api_error(404, "NOT_FOUND", "设备不存在")

    @admin_router.post("/devices/{device_id}/role")
    def admin_assign_device_role(request: Request, device_id: str, body: DeviceRoleAssignRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            dev = state.store.assign_device_role(device_id, body.role_id)
            return JSONResponse({"device": dev})
        except KeyError as exc:
            return api_error(404, "NOT_FOUND", str(exc))
        except AssetDisabledError as exc:
            return api_error(422, exc.code, str(exc))
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))


def register_device_client_routes(device_router: APIRouter, state: Any) -> None:
    @device_router.post("/heartbeat")
    def device_heartbeat(request: Request, body: DeviceHeartbeatRequest) -> Response:
        dev, err = _authenticate_device(request, state)
        if err is not None:
            return err
        assert dev is not None
        updated = state.store.record_device_heartbeat(
            dev["id"],
            client_version=body.client_version,
            reported_role_id=body.role_id,
            client_ip=_client_ip(request),
        )
        assigned_role = state.store.get_role(updated["role_id"]) if updated.get("role_id") else state.store.get_default_role()
        return JSONResponse(
            {
                "ok": True,
                "device_id": updated["id"],
                "status": updated["status"],
                "assigned_role": _sanitize_role_for_client(assigned_role, store=state.store),
                "pending_role_id": updated.get("pending_role_id"),
                "server_mode": state.runtime_mode.get("mode", "mock"),
            }
        )

    @device_router.get("/role")
    def device_get_role(request: Request) -> Response:
        dev, err = _authenticate_device(request, state)
        if err is not None:
            return err
        assert dev is not None
        pending_id = dev.get("pending_role_id")
        role = None
        if pending_id:
            pending_role = state.store.get_role(pending_id)
            if pending_role is not None and pending_role.get("is_enabled"):
                role = pending_role
            else:
                pending_id = None
        if role is None:
            role = state.store.get_role(dev["role_id"]) if dev.get("role_id") else state.store.get_default_role()
        return JSONResponse(
            {
                "ok": True,
                "device_id": dev["id"],
                "role": _sanitize_role_for_client(role, store=state.store),
                "pending_role_id": pending_id,
            }
        )

