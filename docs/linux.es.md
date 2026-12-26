# Jellywheel en Linux

[English](linux.md) · **Español** · [Volver al README](../README.es.md)

## Qué necesita

- **Ubuntu 24.04, Debian 13, Fedora 40, o una versión más nueva, o Arch**, con systemd. Debian 12 y Ubuntu 22.04 tienen un
  GTK y un libadwaita demasiado viejos para la ventana. Se usa a diario en Ubuntu 24.04 con GNOME; el instalador también se
  corrió en un Fedora 40 limpio, en un contenedor. Los demás no se han probado.
- Python 3.11 o más nuevo, GTK 4.10 y libadwaita 1.5 para la ventana, GTK 3 y libnotify para el ícono.
- `ffmpeg` compilado con LAME, para convertir; `python3-jeepney`, para ver los reproductores; y `libgpod`, para los iPods.
- En GNOME, la [extensión AppIndicator](https://extensions.gnome.org/extension/615/appindicator-support/) para el ícono
  (Ubuntu ya la trae). Sin ella, Jellywheel igual sincroniza al conectar el reproductor, pero no hay ícono.

`install.sh` revisa todo esto y dice qué falta. Para instalarlo de una vez:

```bash
# Ubuntu, Debian
sudo apt install git gettext ffmpeg python3-gi python3-jeepney gir1.2-gtk-3.0 gir1.2-gtk-4.0 gir1.2-adw-1 \
  gir1.2-notify-0.7 gir1.2-ayatanaappindicator3-0.1 libgpod4
```

```bash
# Fedora
sudo dnf install git gettext ffmpeg-free python3-gobject python3-jeepney gtk3 gtk4 libadwaita libnotify \
  libayatana-appindicator-gtk3 libgpod
```

```bash
# Arch
sudo pacman -S --needed git gettext ffmpeg python-gobject python-jeepney gtk3 gtk4 libadwaita libnotify \
  libayatana-appindicator libgpod
```

`gettext` solo hace falta para ver la interfaz en español. El `ffmpeg-free` de Fedora no puede convertir los videoclips
opcionales, porque no trae libx264: para esos, usa el `ffmpeg` de RPM Fusion.

## Qué hace install.sh

Instala solo para tu usuario, sin `sudo`, y corre desde la carpeta donde lo clonaste: no la borres ni la muevas. En orden:

1. revisa qué falta;
2. compila la traducción al español;
3. agrega **Jellywheel** al menú de aplicaciones; y
4. enciende el ícono como un servicio de usuario, `jellywheel.service`, que también arranca con tu sesión.

music-sync viene incluido, así que no se descarga nada más.

## Actualizar

```bash
cd ~/.local/share/jellywheel/app
git pull
./install.sh
```

Si un reproductor se está sincronizando, espera a que termine.

## El servicio

```bash
systemctl --user status jellywheel.service      # ¿está corriendo?
systemctl --user restart jellywheel.service     # reiniciarlo
journalctl --user -u jellywheel.service         # por qué no arrancó
```

**Salir**, en el menú del ícono, lo cierra hasta la próxima sesión o hasta que abras la ventana.

## Desinstalar

```bash
./install.sh uninstall
```

Espera a que termine una sincronización en curso, les devuelve a los reproductores conectados la configuración que tenían
(conecta los demás y córrelo otra vez) y quita el servicio, el acceso del menú y los íconos. Deja, y los lista, tu
configuración, el registro y las copias de las bases de datos de los iPods: mira
[dónde se guarda cada cosa](guide.es.md#dónde-se-guarda-cada-cosa). Después puedes borrar la carpeta.
