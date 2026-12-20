from __future__ import annotations

def mount_learning_routes(target_app):
    """
    NSE-50 runtime compatibility mount.
    Mount /paperclip/learning/* routes from app.api_server into app.main active runtime.
    """
    try:
        from app import api_server
    except Exception as exc:
        print(f"[NSE50] api_server import failed: {exc}")
        return {"mounted": 0, "reason": "api_server_import_failed"}

    source_app = getattr(api_server, "app", None)
    if source_app is None:
        print("[NSE50] api_server.app missing")
        return {"mounted": 0, "reason": "source_app_missing"}

    existing = {getattr(route, "path", "") for route in getattr(target_app, "routes", [])}
    mounted = 0

    for route in getattr(source_app, "routes", []):
        path = getattr(route, "path", "")
        if not path.startswith("/paperclip/learning"):
            continue
        if path in existing:
            continue
        target_app.router.routes.append(route)
        existing.add(path)
        mounted += 1

    print(f"[NSE50] mounted learning routes: {mounted}")
    return {"mounted": mounted, "reason": "ok"}
