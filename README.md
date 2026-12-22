# GL Admin

Home Assistant services for a GL.iNet router on 4.x firmware (built for the GL-MT3600BE "Beryl 7", fw 4.9.2). Same idea as [Orbi Admin](https://github.com/joefishengineer/ha-orbi-admin): the router's own admin API, exposed as HA actions.

## Services (`gl_admin.*`)
| Service | What it does | Changes router? |
|---|---|---|
| `clients` | Known devices: name, IP, MAC, band, online | No |
| `list_reservations` | DHCP address reservations | No |
| `add_reservations` | Reserve IPs one at a time, confirm each in the table | Yes (restarts DHCP, Wi-Fi may blip) |
| `remove_reservations` | Remove reservations by MAC, confirm each | Yes |
| `raw_call` | Any `module.method` with params | Depends on method |
| `backup_config` | Save the settings archive (LuCI "Generate archive") to `/config/gl_backups/` | No |
| `ui_source` | Read a web-UI script and list the API calls it makes | No |

`add_reservations` sends `lan.add_static_bind {mac, ip, name}` plus any `extra` fields. That payload is not yet verified on the router; use `dry_run`, or `ui_source` with `find: add_static_bind` on `/views/gl-sdk4-ui-clients.common.js`, to confirm it first.

## Install
HACS > custom repository `joefishengineer/ha-gl-admin` (Integration) > Download > restart > Add integration "GL Admin". Address `192.168.8.1`, username `root`, the router admin password.

Works alongside the HarvsG GL-iNet integration (separate sign-in session).

## Remove
Delete the integration entry, then remove it in HACS. Nothing on the router is changed by installing or removing.
