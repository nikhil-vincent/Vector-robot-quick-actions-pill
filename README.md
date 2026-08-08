# Vector Actions

A **floating desktop pill** for Anki Vector on **wire-pod**. It appears only while Vector is **online**  and lets you fire common intents without taking SDK control.

| Action | What it does |
|--------|----------------|
| **Explore Start** | Start exploring |
| **Listen for Beat** | Dance / listen for beat |
| **Go to Sleep** | Sleep |
| **Fetch Cube** | Fetch the cube |
| **Go Home** | Return to charger |
| **Trigger "Hey Vector"** | Wake-word style trigger |

Uses the **wire-pod HTTP API only** (does not hold Vector SDK control).


## Screenshots

| Closed pill | Action menu open |
|-------------|------------------|
| ![Vector Actions pill](docs/screenshots/pill-closed.png) | ![Vector Actions menu](docs/screenshots/pill-menu.png) |

---

## Features

| Feature | Detail |
|---------|--------|
| Online-only | Shows when engine stats (`:8888`) are reachable |
| Gradient pill | Rounded Cairo pill; click opens action menu |
| Drag to move | Position saved under `~/.config/vector-quick-actions/` |
| Autostart | Starts at login after install |
| Single instance | File lock prevents duplicate widgets |

---

## Requirements

- Debian / Ubuntu / Raspberry Pi OS (or similar with `apt`)
- Python 3 + GTK 3 + PyGObject + Cairo
- **gtk-layer-shell** (for free placement on Wayland / labwc)
- **[wire-pod](https://github.com/kercre123/wire-pod)** running (default `http://127.0.0.1:8080`)
- Vector on Wi-Fi with engine stats reachable on port **8888**

Dependencies are installed automatically by `install.sh`. wire-pod itself is **not** installed by this package.

---

## Install

```bash
cd vector-quick-actions
sudo ./install.sh
```

Options:

```bash
sudo PREFIX=/usr ./install.sh
sudo INSTALL_USER=alice ./install.sh
```

Start:

```bash
vector-quick-actions &
# or Applications → Vector Actions
```

---

## Controls

| Action | Result |
|--------|--------|
| **Click** pill | Open / close action dropdown |
| **Click** an action | POST intent to wire-pod |
| **Drag** pill | Move anywhere (saved) |

Widget **hides** when Vector is offline and **shows** again when online.

---

## Configuration

Saved under `~/.config/vector-quick-actions/`:

| File | Purpose |
|------|---------|
| `config.json` | `host` (wire-pod URL), `serial` (Vector robot serial number) |
| `position.txt` | Last x,y of the pill |
| `ip.txt` | Optional Vector IP override |

Example `config.json` (`serial` = **Vector robot serial number** — use yours, not a real example):

```json
{
  "host": "http://127.0.0.1:8080",
  "serial": "01234567"
}
```

If `serial` is omitted, the Vector robot serial number is read from `~/.anki_vector/sdk_config.ini` when present. No serial is hardcoded in the app.

### How online is decided

1. IP from (in order): `ip.txt` → wire-pod `botSdkInfo.json` → `~/.anki_vector/sdk_config.ini`
2. TCP connect to `IP:8888`

If that works → pill **shows**. Otherwise → pill **hides**.

---

## Uninstall

```bash
sudo ./uninstall.sh
```

Does not remove wire-pod. Leaves `~/.config/vector-quick-actions/` unless you delete it.

---

## Share

```bash
./pack.sh
# → ../vector-quick-actions-1.0.0.tar.gz
```

Others can unpack and run `sudo ./install.sh`.

---

## License

MIT — see `LICENSE`.  
wire-pod and Vector are separate projects with their own licenses.
