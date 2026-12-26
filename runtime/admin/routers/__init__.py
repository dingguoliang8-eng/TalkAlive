"""Domain-scoped FastAPI routers for TalkAlive Studio."""

from runtime.admin.routers.avatars import register_avatars_routes
from runtime.admin.routers.backgrounds import register_backgrounds_routes
from runtime.admin.routers.devices import register_device_client_routes, register_devices_routes
from runtime.admin.routers.knowledge import register_knowledge_routes
from runtime.admin.routers.roles import register_roles_routes
from runtime.admin.routers.system import register_admin_static_routes, register_system_routes
from runtime.admin.routers.voices import register_voices_routes

__all__ = [
    "register_admin_static_routes",
    "register_avatars_routes",
    "register_backgrounds_routes",
    "register_device_client_routes",
    "register_devices_routes",
    "register_knowledge_routes",
    "register_roles_routes",
    "register_system_routes",
]
