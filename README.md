# Dotfiles

Managed with GNU Stow. Each top-level directory mirrors `$HOME`, so
`stow fish hyprland waybar ...` from this repo symlinks the configs into place.

## Post-clone setup

### Hyprland private config (required)

`hyprland/.config/hypr/hyprland.conf` sources `~/.config/hypr/private.conf`,
which is gitignored because it holds personal values (private URLs, etc.).
Hyprland will log a missing-file error until you create it.

Create it with the variables the main config expects:

```
# ~/.config/hypr/private.conf
$notesDoc = https://docs.google.com/document/d/<your-doc-id>/edit
```

Currently used variables:

| Variable    | Used by                               |
|-------------|---------------------------------------|
| `$notesDoc` | `SUPER+SHIFT+J` opens it via xdg-open |

Add any further personal values here rather than in `hyprland.conf`.

## Workspace overview (SUPER+Tab)

`SUPER+Tab` opens a numbered grid of workspace thumbnails; press the digit
(0 = 10) or click a tile to switch, `Esc` to close. It is two scripts in
`hyprland/.config/hypr/scripts/`:

- `ws-snap.py` — daemon (started by `exec-once`) that listens to Hyprland
  events and screenshots the active workspace with `grim` into
  `~/.cache/hypr-overview/ws-<id>.png`. Thumbnails show the last time you
  were on that workspace, since Wayland can't capture hidden workspaces.
- `ws-overview.py` — the GTK4 layer-shell overlay.

Dependencies: `grim`, `python-gobject`, `gtk4-layer-shell`. Unit tests:
`python3 -m unittest discover -s tests`.
