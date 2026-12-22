"""Constants for GL Admin."""

DOMAIN = "gl_admin"

DEFAULT_HOST = "192.168.8.1"
DEFAULT_USERNAME = "root"

SERVICE_CLIENTS = "clients"
SERVICE_LIST_RESERVATIONS = "list_reservations"
SERVICE_ADD_RESERVATIONS = "add_reservations"
SERVICE_REMOVE_RESERVATIONS = "remove_reservations"
SERVICE_RAW_CALL = "raw_call"
SERVICE_UI_SOURCE = "ui_source"
SERVICE_BACKUP_CONFIG = "backup_config"
BACKUP_FOLDER = "gl_backups"

# Static admin-page files ui_source may read (the GL web UI's own scripts).
UI_PREFIXES = ("/views/", "/js/")
