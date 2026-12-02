"""Учёт филамента для 3D-принтера — точка входа (gunicorn app:app) и командная строка.

Без входа всё доступно только для чтения; редактируют администраторы.
Код разложен по модулям: core (инфраструктура), logic (предметная логика), views/* (страницы), cli (команды).
"""
import os
import re
import sqlite3
import sys

from cli import (
    ask_password,
    cleanup,
    cli_cleanup,
    cli_notify,
    cli_offsite_setup,
    cli_printer_token,
    cli_set_password,
    cli_set_telegram,
    cli_sync,
    notify,
    remove_admin,
    set_admin,
    telegram,
)
from core import (
    CONFIG_PATH,
    DATA_DIR,
    DB_PATH,
    IMPORT_DIR,
    LOGIN_MAX_FAILS,
    MATERIALS,
    THUMB_DIR,
    UPLOAD_DIR,
    admin_users,
    app,
    get_db,
    grams_to_meters,
    init_app,
    init_db,
    load_config,
    pw_version,
    save_config,
    update_config,
)
from logic import (
    COLOR_NEAR,
    agent_module,
    base_material,
    color_distance,
    find_profile,
    maintenance_status,
    parse_duration,
    printer_hours,
    qr_svg,
    saved_mapping,
    slicer_accuracy,
)
import views

__all__ = [
    "COLOR_NEAR",
    "CONFIG_PATH",
    "DATA_DIR",
    "DB_PATH",
    "IMPORT_DIR",
    "LOGIN_MAX_FAILS",
    "MATERIALS",
    "THUMB_DIR",
    "UPLOAD_DIR",
    "admin_users",
    "agent_module",
    "app",
    "ask_password",
    "base_material",
    "cleanup",
    "cli_cleanup",
    "cli_notify",
    "cli_offsite_setup",
    "cli_printer_token",
    "cli_set_password",
    "cli_set_telegram",
    "cli_sync",
    "color_distance",
    "find_profile",
    "get_db",
    "grams_to_meters",
    "init_app",
    "init_db",
    "load_config",
    "maintenance_status",
    "notify",
    "parse_duration",
    "printer_hours",
    "pw_version",
    "qr_svg",
    "remove_admin",
    "save_config",
    "saved_mapping",
    "set_admin",
    "slicer_accuracy",
    "sqlite3",
    "telegram",
    "update_config",
    "views",
]

init_app()

if __name__ == "__main__":
    if sys.argv[1:2] == ["set-password"]:
        cli_set_password(name=sys.argv[2] if len(sys.argv) > 2 else None)
    elif sys.argv[1:2] == ["add-admin"] and len(sys.argv) == 3:
        name = sys.argv[2].strip().lower()
        if not re.fullmatch(r"[\w.-]{1,32}", name):
            sys.exit("Имя: буквы, цифры, точка, дефис.")
        if name in admin_users():
            sys.exit("Уже есть — сменить пароль: app.py set-password %s" % name)
        set_admin(name, ask_password("для «%s»" % name))
        print("Администратор «%s» добавлен." % name)
    elif sys.argv[1:2] == ["remove-admin"] and len(sys.argv) == 3:
        try:
            remove_admin(sys.argv[2].strip().lower())
        except ValueError as e:
            sys.exit(str(e))
        print("Удалён; его входы больше не действуют.")
    elif sys.argv[1:] == ["list-admins"]:
        print("\n".join(admin_users()) or "Администраторов нет.")
    elif sys.argv[1:] == ["set-viewer-password"]:
        cli_set_password("viewer_password_hash", "для просмотра")
    elif sys.argv[1:] == ["clear-viewer-password"]:
        cfg = load_config()
        cfg.pop("viewer_password_hash", None)
        save_config(cfg)
        print("Пароль на просмотр снят — сайт снова открыт для всех.")
    elif sys.argv[1:2] == ["cleanup"]:
        cli_cleanup(dry_run="--dry-run" in sys.argv)
    elif sys.argv[1:] == ["offsite-setup"]:
        cli_offsite_setup()
    elif sys.argv[1:] == ["printer-token"]:
        cli_printer_token()
    elif sys.argv[1:] == ["set-telegram"]:
        cli_set_telegram()
    elif sys.argv[1:2] == ["notify"]:
        cli_notify(force="--force" in sys.argv, quiet="--quiet" in sys.argv)
    elif sys.argv[1:] == ["sync"]:
        cli_sync()
    else:
        app.config["SESSION_COOKIE_SECURE"] = False
        app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 8080)), debug=True)
